// UC-20 in run.py's exported product and synthetic world. Only the upstream
// provider's supplemental rows are switched here. Every command goes through the UI.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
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
const supervisor = "compliance-supervisor";
const owner = "audit-finance-owner";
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
    return Object.fromEntries([lead, reviewer, supervisor, owner].map(key => {
      const actor = items.find(item => item.key === key);
      const role = key === supervisor ? "compliance_supervisor" :
        key === owner ? "control_remediation_owner" : "internal_auditor";
      assert.ok(actor.roles.includes(role) && actor.actor_type === "human");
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
/** @param {{check?: {http?: number}, autoRead?: string}} [options] */
export async function observe(page, url, method, trigger, options = {}) {
  const { check = {}, autoRead } = options;
  const received = Promise.withResolvers();
  const automatic = Promise.withResolvers();
  const failure = Promise.withResolvers();
  let request, response;
  function start(req) {
    if (!request && req.url() === url && req.method() === method) request = req;
    // savedPlan starts a read of its own. See its start before arming reload,
    // without waiting for its body or consuming it as the manual read.
    if (response && req.url() === autoRead && req.method() === "GET") automatic.resolve(undefined);
  }
  function receive(res) {
    if (!request || res.request() !== request) return;
    response = res;
    check.http = res.status();
    received.resolve(undefined);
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

async function audit(page, trace, check, actors, followUp = false) {
  const { width, steps } = check;
  const scope = JSON.parse(readFileSync("audit-scope.json", "utf8"));
  // Use a separate missing-original case. The S20.1 receipt requires all three
  // sampled plans to remain locked at version 6 with exactly five proofs each.
  if (followUp) scope.scopes[0].aggregate_id = randomUUID();
  const title = `${followUp ? "合成缺件" : "合成抽樣"} ${trace.binding.run_id} ${width}`;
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
    if (key === supervisor) await page.getByRole("link", { name: "內部稽核", exact: true }).click();
    const plans = button(page, "稽核計畫與改善");
    if (await plans.getAttribute("aria-pressed") !== "true") await plans.click();
    await workspace.getByRole("heading", { name: "年度／專案稽核", exact: true }).waitFor();
    assert.equal(page.url(), origin + trace.entry);
    if (planId && [lead, reviewer].includes(key)) await workspace.getByRole("button", { name: title }).click();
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
        const saved = body.workpaper_responses ?? body.finding ?? body;
        assert.equal(saved.version, expectedVersion + 1);
        if (saved.plan_id) {
          assert.equal(saved.plan_id, planId);
        } else {
          assert.equal(body.tenant_id, trace.binding.tenant_id);
          if (planId) assert.equal(body.id, planId);
        }
      }
    }
    const step = { action, actor, status: response.status() };
    if (expectedVersion !== undefined) step.expected_version = expectedVersion;
    const savedVersion = body.workpaper_responses?.version ?? body.finding?.version ?? body.version;
    if (savedVersion !== undefined) step.version = savedVersion;
    steps.push(step);
    return { body, step, headers, response, request: method === "POST" ? req.postDataJSON() : null };
  }

  check.stage = "entry";
  rmSync("audit-complete", { force: true });
  await page.goto(origin + trace.entry);
  await enter(lead);
  const brand = trace.binding.channel === "msedge" ? "Microsoft Edge" : "Google Chrome";
  const info = await page.evaluate(async brand => ({
    width: innerWidth, height: innerHeight, locale: navigator.language,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone, brand,
    version: (await Reflect.get(navigator, "userAgentData").getHighEntropyValues(["fullVersionList"]))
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
  if (followUp) {
    await fieldwork(page, check, { enter, exchange, base, workspace, version, refresh, actors, scope });
    delete check.stage;
    delete check.http;
    return;
  }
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

async function fieldwork(page, check, { enter, exchange, base, workspace, version, refresh, actors, scope }) {
  const tab = id => workspace.getByRole("tab", { name: id }).click();
  async function fill(label, payload) {
    const target = form(page, label);
    for (const [name, value] of Object.entries(payload)) {
      const control = target.locator(`[name="${name}"]`);
      if (await control.evaluate(el => el.tagName) === "SELECT") await control.selectOption(value);
      else await control.fill(value);
    }
    return target;
  }
  async function send(label, path, status, prior, payload) {
    const target = await fill(label, payload);
    return exchange(label, base + path, () => button(target, label).click(), status, prior);
  }
  const capture = async (name, target) => {
    await target.evaluate(el => el.scrollIntoView({ block: "center" }));
    await screenshot(page, check, name);
  };
  await enter(lead);
  await tab("S20.2");
  const grant = await send("申請限目的調閱權限", "/access-requests", 201, 2, { reason: "核對合成控制" });
  const pending = grant.body.access_requests.at(-1);
  assert.equal(pending.state, "pending");
  await version(3);
  await capture("limited", workspace.getByText("S20.2：調閱權限不足", { exact: true }));
  await enter(supervisor);
  await form(page, "核定調閱申請").waitFor();
  assert.equal(await workspace.getByRole("tab").count(), 0);
  assert.equal(await button(workspace, "新增稽核計畫").count(), 0);
  await capture("supervisor", form(page, "核定調閱申請"));
  const decision = await send("核定調閱申請", `/access-requests/${pending.id}/decision`, 200, 3,
    { decision: "approve", note: "限本次查核" });
  const approved = decision.body.access_requests.at(-1).decision;
  assert.equal(approved.actor_id, actors[supervisor].actor_id);
  assert.equal(approved.request_sha256, pending.sha256);
  await button(workspace, "核定調閱申請").waitFor({ state: "detached" });

  await enter(lead);
  await tab("S20.2");
  const paper = { title: "查核原件", procedure: "比對原始簽署", conclusion: "缺原件，無法確認",
    missing_kind: "signature", requested_owner_id: actors[owner].actor_id };
  // Lose only the response after the real commit. Read back, then replay the
  // original version, key and bytes through the form and check for duplicates.
  check.stage = "unknown";
  const url = origin + base + "/workpapers";
  let lost;
  await page.route(url, async route => {
    const req = route.request();
    if (req.method() !== "POST") return route.abort();
    const result = await route.fetch({ maxRedirects: 0 });
    lost = { status: result.status(), body: await result.json(), key: req.headers()["idempotency-key"],
      data: req.postDataJSON() };
    await route.abort("failed");
  }, { times: 1 });
  await fill("新增底稿", paper);
  await button(workspace, "新增底稿").click();
  const unknown = workspace.locator('[data-state="unknown"]');
  await unknown.waitFor();
  assert.equal(lost.status, 201);
  assert.deepEqual(lost.data, { title: paper.title, procedure: paper.procedure, conclusion: paper.conclusion,
    sample_ids: [], requested_owner_id: paper.requested_owner_id,
    missing_evidence: [{ kind: paper.missing_kind, status: "not_found" }] });
  check.steps.push({ action: "lost-response", actor: lead, status: lost.status, version: lost.body.version });
  await capture("unknown", unknown);
  const restored = await exchange("read-back", base, refresh, 200);
  assert.deepEqual(restored.body.workpapers, lost.body.workpapers);
  assert.equal(restored.body.workpapers.length, 1);
  await version(5);
  await tab("S20.2");
  await fill("新增底稿", paper);
  const replay = await exchange("replay", base + "/workpapers", () => button(workspace, "新增底稿").click(), 201, 4);
  assert.equal(replay.headers["idempotency-key"], lost.key);
  assert.deepEqual(replay.request, lost.data);
  assert.equal(await replay.response.headerValue("idempotency-replayed"), "true");
  assert.deepEqual(replay.body.workpapers, restored.body.workpapers);
  const paperId = replay.body.workpapers[0].id;
  await unknown.waitFor({ state: "detached" });
  await workspace.getByText("已核對原請求回執", { exact: false }).waitFor();
  await capture("recovered", workspace.getByText("S20.2：原證據缺失", { exact: true }));

  await enter(owner);
  await capture("reply", form(page, "回覆底稿"));
  const reply = await send("回覆底稿", `/workpapers/${paperId}/responses`, 201, 5,
    { evidence_status: "original_not_found", explanation: "原件未保存" });
  assert.equal(reply.body.workpaper_responses.responses[0].actor_id, actors[owner].actor_id);
  await button(workspace, "回覆底稿").waitFor({ state: "detached" });
  await enter(lead);
  await tab("S20.3");
  const title = "合成簽署缺件";
  const assigned = await send("指派分級缺失", "/findings", 201, 6, {
    title, description: "補充控制證明", severity: "high", due: scope.period_end,
    paper: paperId, owner: actors[owner].actor_id,
  });
  const finding = assigned.body.findings[0];
  assert.equal(finding.workpaper_id, paperId);
  await version(7);
  await enter(owner);
  await workspace.locator("summary").filter({ hasText: title }).click();
  assert.equal(await button(workspace, "提交獨立複查").count(), 0);
  const path = "/findings/" + finding.id;
  const sent = await send("提交改善證據", path + "/remediation", 200, 7,
    { summary: "已宣導", evidence: "待補運作證明" });
  assert.equal(sent.body.finding.state, "submitted");
  await workspace.getByText("已提交改善證據，等候指定內稽複查。").waitFor();
  await enter(reviewer);
  await tab("S20.3");
  const panel = workspace.locator("#audit-finding-" + finding.id);
  await panel.locator("summary").click();
  await capture("review", form(page, "提交獨立複查"));
  const review = await send("提交獨立複查", path + "/review", 200, 8,
    { decision: "return", note: "無運作證明", unmet_conditions: "補交新控制期間與附件" });
  assert.equal(review.request.submission_sha256, sent.body.finding.submissions[0].sha256);
  await version(9);
  const final = await exchange("returned", base, refresh, 200);
  assert.equal(final.body.version, 9);
  assert.equal(final.body.workpapers.length, 1);
  assert.equal(final.body.findings[0].state, "returned");
  assert.equal(final.body.findings[0].reviews[0].actor_id, actors[reviewer].actor_id);
  assert.deepEqual(final.body.findings[0].reviews[0].unmet_conditions, ["補交新控制期間與附件"]);
  await tab("S20.3");
  await panel.locator("summary").click();
  await capture("returned", panel);
  await enter(owner);
  await workspace.locator("summary").filter({ hasText: title }).click();
  await capture("resubmit", form(page, "重新提送補正"));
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
      let followUp = false;
      await context.routeWebSocket("**/*", socket => socket.close());
      await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        if (url.origin === origin && !url.username && !url.password) {
          if (request.method() === "GET") return route.continue();
          if (request.method() === "POST" && (url.pathname === api || url.pathname.startsWith(api + "/"))
              && (!sealSent || (followUp && !url.pathname.endsWith("/evidence-pack")))) {
            sealSent ||= url.pathname.endsWith("/evidence-pack");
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
        if (width === 1440) {
          followUp = true;
          const extra = { width, steps: [], screenshots: {} };
          try {
            await audit(page, trace, extra, actors, true);
            assert.ok(!unhealthy);
            extra.result = "PASS";
          } finally {
            if (!extra.result) {
              check.stage = extra.stage ?? "fieldwork";
              extra.result = "FAIL";
            }
            // Hosted CI retains audit.log and audit-*.png. Keep the closed S20.1
            // receipt schema intact and emit only non-secret supplemental evidence.
            console.log("UC-20-B/C", JSON.stringify({ sha: binding.product_sha, run: binding.run_id, ...extra }));
          }
        }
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
