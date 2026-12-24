// S21.4. Observe the mounted FunnelScreen and its unmodified, authenticated GETs.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const [origin, output] = process.argv.slice(2);
const api = "/api/v1/analytics/";
const metric = "service_cost_per_customer";
const records = `metrics/${metric}/records`;
const group = "online_model";
const finance = "finance-operator";
const service = "service-agent";
const gap = { period_start: "2026-11-02", period_end: "2026-12-01", mode: "module_data" };
const mock = { period_start: "2026-12-01", period_end: "2027-01-01", mode: "mock_reconciliation" };
const exact = (locator, text) => locator.getByText(text, { exact: true }).waitFor();
const button = (locator, name) => locator.getByRole("button", { name, exact: true });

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
    return Object.fromEntries([finance, service, "sales", "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      assert.ok(actor.actor_type === "human" && actor.roles.includes(key.replace("-", "_")));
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
  const path = join(output, `analytics-${state}-${check.width}.png`);
  const png = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = createHash("sha256").update(png).digest("hex");
}

function denied(body) {
  assert.equal(body.code, "ANALYTICS_ACCESS_DENIED");
  assert.equal(body.status, 403);
  assert.deepEqual(Object.keys(body).sort(), ["code", "correlation_id", "detail", "retryable", "status", "title", "type"]);
  return body.code;
}

async function analytics(page, trace, check, actors) {
  const panel = page.getByRole("region", { name: "經營分析與單位服務經濟" });
  const identity = page.locator(".identity select");
  const mode = panel.getByLabel("資料模式");
  const start = panel.getByLabel("起始日");
  const end = panel.getByLabel("結束日");
  const cost = panel.getByRole("row").filter({ has: page.getByText("每戶服務成本", { exact: true }) });
  const economics = panel.locator(".analytics-economics");
  const drill = panel.getByRole("region", { name: "指標來源紀錄" });
  const groupRow = cost.getByRole("listitem").filter({ hasText: group });
  const { steps } = check;
  // Count requests from the page separately from the explicit negative API checks below.
  let detailRequests = 0;
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (path === api + records || path === api + "service-economics") detailRequests++;
  });
  const formatTime = at => page.evaluate(value => new Intl.DateTimeFormat("zh-TW", {
    timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium",
  }).format(new Date(value)), at);

  function observe(path) {
    return page.waitForResponse(response => response.url().startsWith(origin + api + path + "?"));
  }

  // A matching URL alone does not establish the role, filter, snapshot or HTTP outcome.
  async function exchange(response, actor, query, status = 200) {
    const request = response.request();
    assert.equal(request.method(), "GET");
    assert.ok((await request.allHeaders()).authorization === actors[actor].authorization);
    assert.equal(await identity.inputValue(), actor);
    const url = new URL(request.url());
    assert.equal(url.searchParams.size, Object.keys(query).length);
    const params = Object.fromEntries(url.searchParams);
    assert.deepEqual(params, query);
    assert.equal(response.status(), status);
    const step = { actor, path: url.pathname, query: params, status: response.status() };
    steps.push(step);
    // useAnalytics throws on status 403 without consuming the body. Do not wait
    // for Chrome to finish that stream. Check the problem via an independent GET.
    if (status === 403) return { step };
    const body = await response.json();
    Object.assign(step, { period: body.period, mode: body.mode, metric_version: body.metric_version });
    return { body, step };
  }

  async function checkDenial(actor, path, query) {
    check.stage = actor + "-" + path;
    const body = await read(api + path + "?" + new URLSearchParams(query), actors[actor], 403);
    steps.push({ actor, path: api + path, query, status: body.status, code: denied(body) });
  }

  async function apply(actor, filters) {
    await mode.selectOption(filters.mode);
    await start.fill(filters.period_start);
    await end.fill(filters.period_end);
    assert.deepEqual([await start.inputValue(), await end.inputValue(), await mode.inputValue()],
      [filters.period_start, filters.period_end, filters.mode]);
    const [summary, money] = await Promise.all([observe("metrics"),
      actor === finance ? observe("service-economics") : null, button(panel, "套用").press("Enter")]);
    check.stage = actor + "-response";
    const { body, step } = await exchange(summary, actor, filters, actor === "sales" ? 403 : 200);
    if (actor === "sales") {
      check.stage = "denied-alert";
      await exact(panel.getByRole("alert"), "目前身分無權查看此資料。");
      assert.equal(await panel.locator("table, .analytics-drill, .analytics-economics").count(), 0);
      step.message = await panel.getByRole("alert").locator("p").innerText();
      step.tables = await panel.getByRole("table").count();
      step.detail_requests = detailRequests;
      assert.equal(step.detail_requests, 0);
      return;
    }

    const { period, metric_version } = body;
    const isMock = filters.mode === mock.mode;
    assert.equal(body.mode, filters.mode);
    assert.deepEqual([period.start, period.end, period.timezone], [filters.period_start, filters.period_end, "Asia/Taipei"]);
    await exact(panel, `${period.start} 至 ${period.end}（不含） · ${period.timezone} · 快照 ${await formatTime(period.as_of)} · 指標口徑 ${metric_version}`);
    if (isMock) await exact(panel, "合成對帳情境 · 固定測試資料 · 公司制度待核定");
    else assert.equal(await panel.getByRole("note").count(), 0);
    const item = body.metrics.find(row => row.id === metric);
    const { id, source_version, state, value, numerator, denominator, gaps, can_drill } = item;
    const source = cost.locator("td").nth(1);
    await exact(source, `${item.source} · ${source_version}`);
    Object.assign(step, { id, source_version, state, value, numerator, denominator, gaps, can_drill,
      can_view_economics: body.can_view_economics, snapshot_visible: true,
      mock_label: await panel.getByRole("note").count() });
    const pinned = { ...filters, as_of: period.as_of };
    if (money) {
      check.stage = isMock ? "mock-economics" : "gap-economics";
      const child = await exchange(money, actor, pinned);
      const data = child.body;
      assert.deepEqual(data.period, period);
      assert.equal(data.metric_version, metric_version);
      assert.equal(data.mode, body.mode);
      await economics.getByRole("heading", { name: "三條服務鏈的收入與成本" }).waitFor();
      const cells = economics.getByRole("row").filter({ hasText: "服務貢獻" }).getByRole("cell");
      const contributions = await cells.allInnerTexts();
      assert.equal(contributions.length, 4);
      for (const message of data.gaps) await exact(economics, message);
      Object.assign(child.step, { state: data.state, gaps: data.gaps, close_state: data.close_state,
        total_cost: data.total_cost, contribution: data.contribution, contributions, gaps_visible: true });
    }
    check.stage = actor === service ? "restricted" : isMock ? "cost" : "gap";
    if (!isMock) {
      await exact(source, "尚缺完整成本清冊及可核對的同期有效服務戶。");
      step.display = await cost.locator("td").first().locator(":scope > strong").innerText();
      assert.equal(step.display, "不可計算");
      step.gaps_visible = true;
      await screenshot(page, check, "gap", cost);
    } else {
      const segment = item.groups.find(row => row.key === group);
      step.segment = segment;
      // Finance must finish checking costs before the value can be displayed.
      await exact(groupRow, "124.175 元");
      step.display = await groupRow.locator("strong").innerText();
      step.buttons = await cost.getByRole("button").count();
      if (actor === service) {
        assert.equal(step.buttons, 0);
        step.detail_requests = detailRequests;
        assert.equal(step.detail_requests, 0);
        step.details = await panel.locator(".analytics-drill, .analytics-economics").count();
        assert.equal(step.details, 0);
        assert.equal(await panel.getByText("shared-study-1", { exact: true }).count(), 0);
        await screenshot(page, check, "restricted", cost);
      }
    }
    return { pinned, summary: step };
  }

  check.stage = "entry";
  await page.goto(origin + trace.entry);
  await economics.getByRole("heading", { name: "三條服務鏈的收入與成本" }).waitFor();
  assert.equal(page.url(), origin + trace.entry);
  assert.equal(await identity.inputValue(), finance);
  check.stage = "gap";
  await apply(finance, gap);
  check.stage = "reconciliation";
  const { pinned, summary } = await apply(finance, mock);
  await screenshot(page, check, "summary", panel.locator("form"));

  check.stage = "drill";
  const [response] = await Promise.all([observe(records), button(groupRow, "查看分層來源").click()]);
  const { body, step } = await exchange(response, finance, { ...pinned, offset: "0", group });
  assert.deepEqual(body.period, summary.period);
  assert.equal(body.metric_version, summary.metric_version);
  assert.equal(body.source_version, summary.source_version);
  assert.equal(body.mode, summary.mode);
  assert.equal(body.metric, metric);
  assert.equal(body.records.length, 1);
  const row = body.records[0];
  assert.equal(row.group, group);
  assert.ok(row.sources.length && row.sources.every(s => s.module === "MOCK" && s.version === body.source_version));
  await exact(drill, "共 1 筆授權紀錄");
  await exact(drill, "248.35 / 2");
  const refs = drill.getByRole("listitem");
  assert.equal(await refs.count(), row.sources.length);
  for (const [i, ref] of row.sources.entries()) {
    await exact(refs.nth(i), `${ref.module} ${ref.resource} ${ref.id} · ${await formatTime(ref.at)} · ${ref.version}`);
  }
  Object.assign(step, { metric: body.metric, source_version: body.source_version, gaps: body.gaps,
    records: body.records, total: body.total, next_offset: body.next_offset,
    visible_ids: await drill.locator("code").allInnerTexts(), editable: await drill.locator("form,input,textarea,select").count() });
  await screenshot(page, check, "drill", drill);

  check.stage = "restricted";
  detailRequests = 0;
  await identity.selectOption(service);
  await drill.waitFor({ state: "detached" });
  await cost.waitFor();
  const { pinned: restricted } = await apply(service, mock);
  // There is no UI action for this role. Verify both server boundaries with that same synthetic actor.
  await checkDenial(service, records, { ...restricted, offset: "0", group });
  await checkDenial(service, "service-economics", restricted);
  check.stage = "denied";
  await identity.selectOption("sales");
  await panel.getByRole("alert").waitFor();
  await apply("sales", mock);
  await checkDenial("sales", "metrics", mock);
  check.stage = "denied-screenshot";
  await screenshot(page, check, "denied", panel.getByRole("alert"));
  assert.equal(page.url(), origin + trace.entry);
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
        if (check.write_requests || check.external_requests) return route.abort();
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
        await withinDeadline(analytics(page, trace, check, actors));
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
        assert.ok(!unhealthy && !check.write_requests && !check.external_requests);
        check.result = "PASS";
        delete check.stage;
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S21.4", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "analytics.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

main().catch(() => {
  console.error("S21.4 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
