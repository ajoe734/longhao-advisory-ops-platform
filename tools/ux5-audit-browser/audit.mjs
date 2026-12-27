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
const gap = "母體缺少成功或失敗紀錄。請資料責任人核對並補足各類結果。母體缺少結果類型：failed。確認後請按「重新載入」核對計畫。";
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
    assert.ok(headers.authorization === actors[actor].authorization, "unexpected command actor");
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
  assert.ok(info.version, "browser brand absent");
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
      assert.equal(body.code, "AUDIT_POPULATION_OUTCOME_GAP");
      const alert = sample.getByRole("alert");
      await alert.waitFor();
      step.message = (await alert.innerText()).split("（")[0];
      assert.equal(step.message, gap);
      assert.equal(await button(workspace, sealButton).count(), 0);
      await capture(page, check, alert, gap);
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
  const short = await sources("initial", () => enter(lead), ["success"]);
  await select(short[0], 2, true);
  // A rejected command must leave the approved version intact. Reload through the UI.
  const unchanged = await exchange("unchanged", base, refresh, 200);
  assert.equal(unchanged.body.id, planId);
  assert.equal(unchanged.body.version, 2);
  unchanged.step.samples = unchanged.body.samples;
  unchanged.step.evidence_pack = unchanged.body.evidence_pack;
  assert.deepEqual(unchanged.body.samples, []);
  assert.equal(unchanged.body.evidence_pack, null);
  await form(page, sampleButton).waitFor();

  const note = "請補足失敗及拒絕事件";
  const gapForm = form(page, "要求補足母體");
  await gapForm.getByLabel("母體缺口說明與要求補足事項").fill(note);
  const recorded = await exchange("record-gap", base + "/population-gaps",
    () => button(gapForm, "要求補足母體").click(), 201, 2);
  assert.deepEqual(recorded.request, {note});
  const [entry] = recorded.body.population_gaps;
  assert.deepEqual(entry.missing_outcomes, ["failed"]);
  assert.equal(entry.code, "AUDIT_POPULATION_OUTCOME_GAP");
  Object.assign(recorded.step, {gap_id: entry.id, missing: entry.missing_outcomes});
  await version(3);
  await capture(page, check, workspace.getByText("S20.1：母體不全", {exact:true}), "S20.1：母體不全");
  const basis = await exchange("basis", base + "/population",
    () => button(workspace, "查詢母體與鎖樣依據").click(), 200);
  assert.deepEqual(basis.body.population_gaps, [entry]);
  basis.step.gap_id = basis.body.population_gaps[0].id;
  const text = "缺漏結果：失敗 · " + note;
  await capture(page, check, workspace.locator("li").filter({hasText:text}), text);
}

export function checkTarget(target, expected, width) {
  const {actual, box, visible, viewport} = target;
  assert.deepEqual(viewport, [width, 900]);
  assert.ok(actual.includes(expected), expected);
  assert.ok(visible, "target obscured");
  assert.ok(box.x >= 0 && box.y >= 0 && box.width > 0 && box.height > 0 &&
    box.x + box.width <= width && box.y + box.height <= 900, "target outside viewport");
}

function inspectTarget(el) {
  const {x, y, width, height} = el.getBoundingClientRect();
  const visible = el.checkVisibility({opacityProperty: true, visibilityProperty: true}) &&
    [0.05, 0.5, 0.95].every(dx => [0.1, 0.5, 0.9].every(dy =>
      el.contains(document.elementFromPoint(x + dx * width, y + dy * height))));
  return {actual: el.innerText, box: {x, y, width, height}, visible, viewport: [innerWidth, innerHeight]};
}

async function capture(page, check, locator, expected) {
  await locator.waitFor();
  await locator.evaluate(el => el.scrollIntoView({block: "center", behavior: "instant"}));
  const target = await locator.evaluate(inspectTarget);
  checkTarget(target, expected, check.width);
  const file = check.width + "-" + check.shots.length + ".png";
  const bytes = await page.screenshot({path: join(output, file), animations: "disabled"});
  assert.deepEqual(await locator.evaluate(inspectTarget), target, "target changed during screenshot");
  check.shots.push({...target, file, sha256: createHash("sha256").update(bytes).digest("hex")});
}

export function recordWrites(page, writes) {
  const pending = new Map();
  page.on("request", req => {
    if (req.method() !== "POST") return;
    const row = {url: req.url(), body: req.postData(), match: req.headers()["if-match"],
      key: req.headers()["idempotency-key"]};
    pending.set(req, row);
    writes.push(row);
  });
  page.on("response", res => {
    if (pending.has(res.request())) pending.get(res.request()).status = res.status();
  });
  page.on("requestfailed", req => {
    if (pending.has(req)) pending.get(req).failure = req.failure()?.errorText;
  });
}

async function main() {
  const {binding,widths} = JSON.parse(readFileSync(0,"utf8"));
  const {observe: watch} = await import(pathToFileURL(resolve("tests/e2e/ux5_uat/audit.mjs")));
  observe = watch;
  const actors = await ready(binding);
  const {chromium} = createRequire(resolve("apps/admin/package.json"))("playwright");
  const browser = await chromium.launch({channel:binding.channel,headless:binding.channel==="chrome",args:["--no-proxy-server"]});
  const trace = {binding, origin, platform: process.platform, os_version: release(),
    headed: binding.channel === "msedge", entry:"/admin/?as=internal-auditor#/audit/evidence",checks:[]};
  try {
    for(const width of widths) {
      const page = await browser.newPage({viewport:{width,height:900},locale:"zh-TW",timezoneId:"Asia/Taipei",serviceWorkers:"block"});
      page.setDefaultTimeout(timeout);
      const check = {width,steps:[],writes:[],shots:[],id:"UC-20-A-E01"};
      trace.checks.push(check);
      recordWrites(page, check.writes);
      await page.route("**/*",route=>{
        const req=route.request(), url=new URL(req.url());
        return url.origin===origin && (req.method()==="GET" || (req.method()==="POST" && url.pathname.startsWith(api)))
          ? route.continue():route.abort();
      });
      try {
        await audit(page,trace,check,actors);
        check.result="passed";
      } catch(e) {
        check.result="failed";
        check.error = e.stack;
        check.category = e.code === "ERR_ASSERTION" ? "assertion" : "tool";

        console.error(check.stage,e.stack);
        const file = width + "-failure.png";
        try {
          const bytes = await page.screenshot({path: join(output, file)});
          check.failure = {file, sha256: createHash("sha256").update(bytes).digest("hex")};
        } catch (error) {
          check.captureError = error.message;
        }
        process.exitCode=1;
      } finally {
        writeFileSync(join(output,"receipt.json"),JSON.stringify(trace,null,2));
        await page.close();
      }
    }
  } finally {await browser.close()}
}
let observe;
if(import.meta.url===pathToFileURL(process.argv[1]).href) await main();
