// S20.1 in run.py's exported product and synthetic world. Only the upstream
// provider's supplemental rows are switched here. Every command goes through the UI.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const timeout = 15000;
const api = "/api/v1/audit/plans";
const lead = "internal-auditor";
const reviewer = "audit-reviewer";
const gap = "母體筆數不足以按規則抽樣。請核對來源範圍與抽樣數量。確認後請按「重新載入」核對計畫。";
const button = (root, name) => root.getByRole("button", { name, exact: true });
const form = (page, name) => page.locator("form").filter({ has: button(page, name) });

async function ready(binding) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  const read = async path => {
    const response = await fetch(origin + path, { redirect: "error", signal: AbortSignal.timeout(10000) });
    assert.equal(response.status, 200);
    return response.json();
  };
  for (let attempt = 0; attempt < 60; attempt++) {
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
    return Object.fromEntries([lead, reviewer].map(key => {
      const actor = items.find(item => item.key === key);
      assert.ok(actor.roles.includes("internal_auditor") && actor.actor_type === "human");
      return [key, actor];
    }));
  }
  throw Error("synthetic fixture unavailable");
}

async function screenshot(page, check, state) {
  const path = join(output, `audit-${state}-${check.width}.png`);
  const png = await page.screenshot({ path, timeout: 5000 });
  check.screenshots[state] = createHash("sha256").update(png).digest("hex");
}

// A response event only means headers arrived. An earlier GET may reach that
// point during the click, or be aborted while its body is still in flight.
export async function observe(page, url, method, trigger, { check = {}, autoRead } = {}) {
  const received = Promise.withResolvers();
  const automatic = Promise.withResolvers();
  const failure = Promise.withResolvers();
  let request, response;
  function start(req) {
    if (!request && req.url() === url && req.method() === method) request = req;
    // savedPlan starts a read of its own. See its start before arming reload,
    // without waiting for its body or consuming it as the manual read.
    if (response && req.url() === autoRead && req.method() === "GET") automatic.resolve();
  }
  function receive(res) {
    if (!request || res.request() !== request) return;
    response = res;
    check.http = res.status();
    received.resolve();
  }
  function failed(req) {
    if (req === request) failure.reject(new Error("Audit request failed"));
  }
  const closed = () => failure.reject(new Error("Audit page unavailable"));
  const listeners = { request: start, response: receive, requestfailed: failed, close: closed, crash: closed };
  for (const [event, handler] of Object.entries(listeners)) page.on(event, handler);
  const timer = setTimeout(() => failure.reject(new DOMException("Audit exchange timed out", "TimeoutError")), timeout);
  try {
    const read = received.promise.then(async () => {
      const body = await response.json();
      if (autoRead && response.ok()) await automatic.promise;
      return { response, body };
    });
    const action = Promise.resolve().then(trigger);
    const [result] = await Promise.race([Promise.all([read, action]), failure.promise]);
    return result;
  } finally {
    clearTimeout(timer);
    for (const [event, handler] of Object.entries(listeners)) page.off(event, handler);
  }
}

export function verifyReload(locked, read) {
  assert.deepEqual(read.body, locked.body);
  assert.equal(read.body.version, 6);
  assert.equal(read.body.state, "evidence_ready");
  assert.ok(!read.body.allowed_actions.includes("sample_audit_evidence"));
  assert.ok(!read.body.allowed_actions.includes("seal_audit_evidence_pack"));
  read.step.pack_sha256 = read.body.evidence_pack.sha256;
  assert.deepEqual(read.body.evidence_pack.sample_ids, read.body.samples.map(s => s.id));
}

async function audit(page, trace, check, actors) {
  const { width, steps } = check;
  const scope = JSON.parse(readFileSync("audit-scope.json", "utf8"));
  const title = `合成抽樣 ${trace.binding.run_id} ${width}`;
  const identity = page.locator(".identity select");
  const workspace = page.locator(".audit-workspace");
  const sampleButton = "選樣並保存取證工時";
  const sealButton = "封存證據包";
  const version = n => workspace.getByText(`計畫版本 ${n} ·`).waitFor();
  let planId;
  let actor = lead;

  async function enter(key) {
    if (key !== actor) await identity.selectOption(key);
    actor = await identity.inputValue();
    assert.equal(actor, key);
    const plans = button(page, "稽核計畫與改善");
    if (await plans.getAttribute("aria-pressed") !== "true") await plans.click();
    await workspace.getByRole("heading", { name: "年度／專案稽核", exact: true }).waitFor();
    assert.equal(page.url(), origin + trace.entry);
    if (planId) await workspace.getByRole("button", { name: title }).click();
  }

  // Observe the actual request/response pair without retaining any headers or credentials.
  async function exchange(action, path, trigger, status, expectedVersion, autoRead) {
    const method = expectedVersion === undefined ? "GET" : "POST";
    check.stage = action;
    delete check.http;
    const { response, body } = await observe(page, origin + path, method, trigger, { check, autoRead });
    const req = response.request();
    const headers = await req.allHeaders();
    assert.equal(headers.authorization, actors[actor].authorization);
    if (response.status() !== status && typeof body.code === "string" && /^[A-Z_]{1,80}$/.test(body.code)) {
      check.code = body.code;
    }
    assert.equal(response.status(), status);
    if (method === "POST") {
      assert.ok(headers["idempotency-key"]);
      assert.equal(headers["if-match"], expectedVersion ? `"${expectedVersion}"` : undefined);
      if (status !== 409) {
        assert.equal(body.version, expectedVersion + 1);
        assert.equal(body.tenant_id, trace.binding.tenant_id);
        if (planId) assert.equal(body.id, planId);
      }
    }
    const step = { action, actor, status: response.status() };
    if (expectedVersion !== undefined) step.expected_version = expectedVersion;
    if (body.version !== undefined) step.version = body.version;
    steps.push(step);
    return { body, step, request: method === "POST" ? req.postDataJSON() : null };
  }

  check.stage = "entry";
  rmSync("audit-complete", { force: true });
  await page.goto(origin + trace.entry);
  await enter(lead);
  const brand = trace.binding.channel === "msedge" ? "Microsoft Edge" : "Google Chrome";
  const info = await page.evaluate(async brand => ({
    width: innerWidth, height: innerHeight, locale: navigator.language,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone, brand,
    version: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"]))
      .fullVersionList.find(item => item.brand === brand)?.version,
  }), brand);
  assert.equal(info.width, width);
  Object.assign(check, info);

  check.stage = "create";
  await button(workspace, "新增稽核計畫").click();
  const create = form(page, "建立計畫並送核定");
  await create.getByLabel("計畫類型").selectOption("annual");
  await create.getByLabel("計畫名稱").fill(title);
  await create.getByLabel("查核目的").fill("合成稽核");
  await create.getByLabel("來源期間起日").fill(scope.period_start);
  await create.getByLabel("來源期間迄日").fill(scope.period_end);
  await create.getByLabel("獨立內稽複查員").selectOption(actors[reviewer].actor_id);
  await create.getByLabel("來源主體類型").selectOption(scope.scopes[0].aggregate_type);
  await create.getByLabel("來源主體 UUID").fill(scope.scopes[0].aggregate_id);
  const planning = {
    legal_entity: "合成法人", sampling_method: "依核定排序抽樣", resources: "合成查核組",
    schedule: "按計畫分期執行", exclusion_reason: "無排除項目",
  };
  for (const [key, value] of Object.entries(planning)) {
    await create.locator(`textarea[name="${key}"]`).fill(value);
  }
  const draft = await exchange("create", api, () => button(create, "建立計畫並送核定").click(), 201, 0);
  assert.deepEqual(draft.request, { ...scope, ...planning, kind: "annual", title, objective: "合成稽核",
    reviewer_id: actors[reviewer].actor_id });
  assert.equal(draft.body.state, "draft");
  check.plan_id = planId = draft.body.id;
  const base = api + "/" + planId;
  await version(1);

  check.stage = "approve";
  await enter(reviewer);
  const approval = form(page, "核定期間與主體");
  await approval.getByLabel("核定依據").fill("合成核定");
  const approved = await exchange("approve", base + "/approval",
    () => button(approval, "核定期間與主體").click(), 200, 1);
  assert.deepEqual(approved.request, { note: "合成核定" });
  assert.equal(approved.body.approval.actor_id, actors[reviewer].actor_id);
  assert.equal(approved.body.approval.scope_sha256, draft.body.scope_sha256);
  await version(2);

  const refresh = () => button(workspace, "重新載入").click();
  async function sources(action, trigger, expected) {
    const { body, step } = await exchange(action, base + "/source-events", trigger, 200);
    assert.equal(body.next_cursor, null);
    assert.deepEqual(body.items.map(row => row.outcome), expected);
    const options = form(page, sampleButton).locator("select option");
    await options.nth(expected.length - 1).waitFor({ state: "attached" });
    step.ids = await options.evaluateAll(rows => rows.map(row => row.value));
    assert.deepEqual(step.ids, body.items.map(row => row.id));
    return body.items;
  }

  async function select(row, expectedVersion, blocked = false) {
    const sample = form(page, sampleButton);
    await sample.getByLabel("選取原始事件").selectOption(row.id);
    await sample.getByLabel("選樣依據").fill("合成選樣");
    await sample.getByLabel("實際取證工時").fill("10");
    const { body, step, request } = await exchange(blocked ? "reject" : "sample", base + "/samples",
      () => button(sample, sampleButton).click(), blocked ? 409 : 201, expectedVersion);
    step.source_id = request.source_event_id;
    assert.deepEqual(request, { source_event_id: row.id, collection_minutes: 10, selection_reason: "合成選樣" });
    if (blocked) {
      step.code = body.code;
      assert.equal(body.code, "AUDIT_POPULATION_INSUFFICIENT");
      const alert = sample.getByRole("alert");
      await alert.waitFor();
      step.message = (await alert.innerText()).split("（")[0];
      assert.equal(step.message, gap);
      assert.equal(await button(workspace, sealButton).count(), 0);
      await screenshot(page, check, "gap");
      return;
    }
    const saved = body.samples.at(-1);
    assert.deepEqual(saved.source, row);
    step.sample_id = saved.id;
    step.source_sha256 = saved.source_sha256;
    await version(body.version);
    assert.equal(await button(workspace, sealButton).count(), body.version === 5 ? 1 : 0);
  }

  check.stage = "insufficient";
  const short = await sources("initial", () => enter(lead), ["success", "failed"]);
  await select(short[0], 2, true);
  // A rejected command must leave the approved version intact. Reload through the UI.
  const unchanged = await exchange("unchanged", base, refresh, 200);
  assert.equal(unchanged.body.id, planId);
  assert.equal(unchanged.body.version, 2);
  assert.deepEqual(unchanged.body.samples, []);
  assert.equal(unchanged.body.evidence_pack, null);
  await form(page, sampleButton).waitFor();
  check.stage = "supplement";
  writeFileSync("audit-complete", "");
  const full = await sources("supplement", refresh, ["success", "failed", "denied"]);
  assert.deepEqual(full.slice(0, 2), short);
  check.stage = "sample";
  for (const [i, row] of full.entries()) await select(row, 2 + i);

  check.stage = "lock";
  const seal = form(page, sealButton);
  await seal.getByLabel("證據完整性說明").fill("合成鎖樣");
  const locked = await exchange("lock", base + "/evidence-pack",
    () => button(seal, sealButton).click(), 200, 5, origin + base);
  await version(6);
  const read = await exchange("reload", base, refresh, 200);
  verifyReload(locked, read);
  await version(6);
  await workspace.getByText(read.step.pack_sha256, { exact: true }).waitFor();
  assert.equal(await button(workspace, sampleButton).count() + await button(workspace, sealButton).count(), 0);
  check.stage = "original";
  for (const sample of read.body.samples) {
    const panel = workspace.locator(`details[id="audit-sample-${sample.id}"]`);
    await panel.locator("summary").click();
    const { body, step } = await exchange("original", base + "/samples/" + sample.id + "/evidence",
      () => button(panel, "唯讀查看原始證據").click(), 200);
    assert.equal(body.id, sample.source.id);
    assert.equal(body.source_sha256, sample.source_sha256);
    assert.equal(body.captured_at, sample.captured_at);
    await panel.locator("dd").filter({ hasText: body.id }).waitFor();
    await panel.getByText(body.source_sha256, { exact: true }).waitFor();
    assert.equal(await panel.locator("input,select,textarea,form").count(), 0);
    Object.assign(step, { sample_id: sample.id, snapshot: body, readonly: true });
    await panel.locator("summary").click();
  }
  await workspace.getByText("證據包封存", { exact: true }).evaluate(el => el.scrollIntoView({ block: "center" }));
  await screenshot(page, check, "locked");
  assert.equal(page.url(), origin + trace.entry);
  assert.equal(await identity.inputValue(), lead);
  delete check.http;
  delete check.stage;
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
  const browser = await chromium.launch({
    channel: binding.channel, headless: !headed, args: ["--no-proxy-server"],
  });
  const trace = { binding, entry, platform: process.platform, os_version: release(), headed, checks: [] };
  try {
    for (const width of widths) {
      const context = await browser.newContext({ viewport: { width, height: 900 }, locale: "zh-TW",
        timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
      let unhealthy = false;
      let sealSent = false;
      await context.routeWebSocket("**/*", socket => socket.close());
      await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        if (url.origin === origin && !url.username && !url.password) {
          if (request.method() === "GET") return route.continue();
          if (!sealSent && request.method() === "POST" && url.pathname.startsWith(api)) {
            sealSent = url.pathname.endsWith("/evidence-pack");
            return route.continue();
          }
        }
        unhealthy = true;
        return route.abort();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(timeout);
      page.on("pageerror", () => { unhealthy = true; });
      page.on("crash", () => { unhealthy = true; });
      const check = { width, steps: [], screenshots: {} };
      trace.checks.push(check);
      try {
        await audit(page, trace, check, actors);
        assert.ok(!unhealthy);
        check.result = "PASS";
      } catch (error) {
        check.result = "FAIL";
        check.stage ??= "page-health";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S20.1", width, check.stage, check.failure, check.http ?? "");
        process.exitCode = 1;
      } finally {
        await context.close();
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "audit.json"), JSON.stringify(trace, null, 2));
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S20.1 setup or capture failed. Check the synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
