// UC-20 in run.py's exported product and synthetic world. Only the upstream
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

async function audit(page, trace, check, actors, inputs) {
  const { width, steps } = check;
  const scope = JSON.parse(readFileSync("audit-scope.json", "utf8"));
  const phase = check.id;
  if (phase === "field") scope.scopes[0].aggregate_id = inputs.restricted.aggregate_id;
  const title = `合成${phase === "UC-20-A-E01" ? "抽樣" : phase} ${trace.binding.run_id} ${width}`;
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
        const saved = body.extension ?? body.workpaper_responses ?? body.finding ?? body;
        assert.equal(saved.version, action === "amend" ? 1 : expectedVersion + 1);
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
    const savedVersion = body.extension?.version ?? body.workpaper_responses?.version ?? body.finding?.version ?? body.version;
    if (savedVersion !== undefined) step.version = savedVersion;
    steps.push(step);
    return { body, step, headers, response, request: method === "POST" ? req.postDataJSON() : null };
  }

  check.stage = "entry";
  rmSync("audit-fresh.json", {force:true});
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

  let draft;
  if (phase === "change") {
    const prior = trace.checks.find(c => c.width === width && c.id === "UC-20-A-E01");
    if (prior.result !== "passed") {
      check.result = "not_run";
      check.reason = "缺少同寬度版本 7 的已封存原計畫";
      return;
    }
    await workspace.getByRole("button", { name: `合成抽樣 ${trace.binding.run_id} ${width}` }).click();
    await version(7);
    const label = "建立變更／緊急版本";
    const change = form(page, label);
    await change.getByLabel("新版本名稱").fill(title);
    await change.getByLabel("範圍與資源影響").fill("增派一組查核人員");
    await change.locator('[name="resources"]').fill("增派查核組");
    draft = await exchange("amend", api + "/" + prior.plan_id + "/amendments",
      () => button(change, label).click(), 201, 7);
    assert.equal(draft.body.supersedes_plan_id, prior.plan_id);
    assert.notEqual(draft.body.id, prior.plan_id);
  } else {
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
    draft = await exchange("create", api, () => button(create, "建立計畫並送核定").click(), 201, 0);
    assert.deepEqual(draft.request, { ...scope, ...planning, kind: "annual", title, objective: "合成稽核",
      reviewer_id: actors[reviewer].actor_id });
  }
  assert.equal(draft.body.state, "draft");
  check.plan_id = planId = draft.body.id;
  const base = api + "/" + planId;
  await version(1);
  // Workbench.createdPlan renders the detail before the refreshed list.
  // Wait for the new selected row above it before measuring either draft.
  await workspace.getByRole("button", { name: title, pressed: true }).waitFor();

  if (phase === "UC-20-A-E01") await show(page, check, workspace, "S20.1：計畫待核定");
  if (phase === "change") await show(page, check, workspace, "資源影響：增派一組查核人員");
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
    assert.equal(await button(workspace, sealButton).count(), body.samples.length === 3 ? 1 : 0);
  }

  const ctx = {enter, exchange, base, workspace, version, refresh, actors, scope, inputs};
  if (phase === "field") return fieldwork(page, check, ctx);
  if (phase !== "UC-20-A-E01") {
    writeFileSync("audit-complete", "");
    const full = await sources("supplement", () => enter(lead), ["success", "failed", "denied"]);
    for (const [i, row] of full.entries()) await select(row, 2 + i);
    if (phase === "change") {
      await show(page, check, workspace, "計畫版本 5 ·");
      return;
    }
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
    await show(page, check, workspace, "S20.1：樣本已鎖");
    check.active = "UC-20-B-N01";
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
      await show(page, check, panel, body.action + " · " + body.outcome,
        panel.locator("dd").filter({hasText: body.aggregate_id}));
      await panel.locator("summary").click();
    }
    return closeCase(page, check, ctx, read.body);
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
  writeFileSync("audit-complete", "");
  const supplied = await sources("supplement", refresh, ["success", "failed", "denied"]);
  assert.deepEqual(supplied[0], short[0]);
  for (const [i, row] of supplied.entries()) await select(row, 3+i);
  const seal = form(page, sealButton);
  await seal.getByLabel("證據完整性說明").fill("合成缺口已補足");
  const locked = await exchange("recovered-lock", base + "/evidence-pack",
    () => button(seal, sealButton).click(), 200, 6, origin + base);
  await version(7);
  assert.deepEqual(locked.body.population_gaps, [entry]);
  assert.equal(await button(workspace, sampleButton).count(), 0);
  const retained = await exchange("retained", base + "/population",
    () => button(workspace, "查詢母體與鎖樣依據").click(), 200);
  assert.deepEqual(retained.body.population_gaps, [entry]);
  retained.step.gap_id = entry.id;
  await show(page, check, workspace, "鎖定樣本：鎖樣版本 7");
  await show(page, check, workspace, "S20.1：樣本已鎖");
}

async function show(page, check, root, text, locator = root.getByText(text)) {
  check.stage = text;
  await capture(page, check, locator, text);
}

function controls(page, workspace, exchange, base) {
  const tab = id => workspace.getByRole("tab", { name: id }).click();
  async function fill(label, payload) {
    const target = form(page, label).filter({visible:true});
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
  return {tab, fill, send};
}

async function fieldwork(page, check, { enter, exchange, base, workspace, version, refresh, actors, scope, inputs }) {
  const {tab, fill, send} = controls(page, workspace, exchange, base);
  const limited = await exchange("hidden", base + "/source-events", () => enter(lead), 200);
  assert.deepEqual(limited.body.items, []);
  limited.step.ids = limited.body.items.map(r => r.id);
  await show(page, check, workspace, "此頁沒有尚未選取的事件。");
  await tab("S20.2");
  const grant = await send("申請限目的調閱權限", "/access-requests", 201, 2, { reason: "核對合成控制" });
  const pending = grant.body.access_requests.at(-1);
  assert.equal(pending.state, "pending");
  await version(3);
  await show(page, check, workspace, "S20.2：調閱權限不足");
  await enter(supervisor);
  await form(page, "核定調閱申請").waitFor();
  assert.equal(await workspace.getByRole("tab").count(), 0);
  assert.equal(await button(workspace, "新增稽核計畫").count(), 0);

  const decision = await send("核定調閱申請", `/access-requests/${pending.id}/decision`, 200, 3,
    { decision: "approve", note: "限本次查核" });
  const approved = decision.body.access_requests.at(-1).decision;
  assert.equal(approved.actor_id, actors[supervisor].actor_id);
  assert.equal(approved.request_sha256, pending.sha256);
  await button(workspace, "核定調閱申請").waitFor({ state: "detached" });

  const visible = await exchange("authorized", base + "/source-events", () => enter(lead), 200);
  assert.deepEqual(visible.body.items.map(r => r.id), [inputs.restricted.id]);
  visible.step.ids = visible.body.items.map(r => r.id);
  await show(page, check, workspace, "m14.synthetic_limited", form(page, "選樣並保存取證工時").locator("select"));
  await tab("S20.2");
  check.active = "UC-20-B-E01";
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
  check.writes.at(-1).upstream_status = lost.status;
  await show(page, check, workspace, "送出結果未知", unknown);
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
  replay.step.replayed = true;
  await show(page, check, workspace, "已核對原請求回執");
  await show(page, check, workspace, "S20.2：原證據缺失");

  await enter(owner);

  const reply = await send("回覆底稿", `/workpapers/${paperId}/responses`, 201, 5,
    { evidence_status: "original_not_found", explanation: "原件未保存" });
  assert.equal(reply.body.workpaper_responses.responses[0].actor_id, actors[owner].actor_id);
  await button(workspace, "回覆底稿").waitFor({ state: "detached" });
  check.active = "UC-20-C-E01";
  await enter(lead);
  await tab("S20.3");
  const title = "合成簽署缺件" + check.width;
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
  await show(page, check, workspace, "S20.3：待改善／待複查");
  await show(page, check, panel, "待獨立複查", panel.locator("summary"));
  await show(page, check, panel, "待補運作證明");
  const refused = await send("提交獨立複查", path + "/review", 409, 8,
    {decision:"close", note:"核對缺件阻擋", recheck_sample_ids:inputs.restricted.id});
  assert.equal(refused.body.code, "AUDIT_OPERATING_PROOF_REQUIRED");
  refused.step.code = refused.body.code;
  await show(page, check, panel, "獨立複查不得結案", form(page, "提交獨立複查").getByRole("alert"));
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
  await show(page, check, panel, "補交新控制期間與附件");
  await show(page, check, workspace, "S20.3：逾期／退回");
  check.active = "UC-20-C-E02";
  await enter(owner);
  await workspace.locator("summary").filter({hasText:title}).click();
  await button(workspace, "查詢展延紀錄").click();
  const due = new Date(Date.parse(scope.period_end) + 7*86400000).toISOString().slice(0,10);
  const request = await send("送出展延申請", path + "/extensions", 201, 9,
    {reason:"待外部查核確認", interim_controls:"每日人工覆核", residual_risk:"漏核", requested_due_on:due});
  const extension = request.body.extension;
  assert.equal(extension.effective_due_on, scope.period_end);
  await enter(reviewer);
  await tab("S20.3");
  await panel.locator("summary").click();
  await button(panel, "查詢展延紀錄").click();
  const saved = await send("送出展延核定", path + "/extensions/" + extension.pending_id + "/decision",
    200, 10, {decision:"approve", note:"核對暫行措施"});
  assert.equal(saved.body.extension.effective_due_on, due);
  assert.equal(saved.body.extension.due_on, scope.period_end);
  await show(page, check, panel, "申請時原期限");
  await show(page, check, panel, "申請新期限");
  await show(page, check, panel, "展延理由：待外部查核確認");
  await show(page, check, panel, "核准展延", panel.locator("p").filter({hasText:"核准展延"}));
}

export function checkTarget(target, expected, width) {
  const {actual, box, visible, viewport} = target;
  assert.deepEqual(viewport, [width, 900]);
  assert.ok(actual.includes(expected), expected);
  assert.ok(visible, "target obscured");
  assert.ok(box.x >= 0 && box.y >= 0 && box.width > 0 && box.height > 0 &&
    box.x + box.width <= width && box.y + box.height <= 900, "target outside viewport");
}

export function inspectTarget(el) {
  const {x, y, width, height} = el.getBoundingClientRect();
  // The rounded status badge has transparent corners. Probe every rendered
  // line of text while keeping the full badge inside the screenshot.
  let regions = [{x, y, width, height}];
  if (el.matches(".audit-badge")) {
    const range = document.createRange();
    range.selectNodeContents(el);
    regions = Array.from(range.getClientRects());
  }
  const visible = el.checkVisibility({opacityProperty: true, visibilityProperty: true}) &&
    regions.length > 0 && regions.every(({x, y, width, height}) =>
      width > 0 && height > 0 && [0.05, 0.5, 0.95].every(dx => [0.1, 0.5, 0.9].every(dy =>
        el.contains(document.elementFromPoint(x + dx * width, y + dy * height)))));
  const actual = el.tagName === "SELECT" ? el.selectedOptions[0].text : el.innerText;
  return {actual, box: {x, y, width, height}, visible, viewport: [innerWidth, innerHeight]};
}

async function capture(page, check, locator, expected) {
  await locator.waitFor();
  await locator.evaluate(el => el.scrollIntoView({block: "center", behavior: "instant"}));
  const target = await locator.evaluate(inspectTarget);
  checkTarget(target, expected, check.width);
  const file = check.id + "-" + check.width + "-" + check.shots.length + ".png";
  const bytes = await page.screenshot({path: join(output, file), animations: "disabled"});
  assert.deepEqual(await locator.evaluate(inspectTarget), target, "target changed during screenshot");
  check.shots.push({...target, expected, file, sha256: createHash("sha256").update(bytes).digest("hex")});
}

export function recordWrites(page, writes) {
  const pending = new Map();
  page.on("request", req => {
    if (req.method() === "GET") return;
    const row = {method:req.method(), url: req.url(), body: req.postData(), match: req.headers()["if-match"],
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
  const {observe: watch, verifyReload: reload} = await import(pathToFileURL(resolve("tests/e2e/ux5_uat/audit.mjs")));
  observe = watch;
  verifyReload = reload;
  const actors = await ready(binding);
  const {chromium} = createRequire(resolve("apps/admin/package.json"))("playwright");
  const browser = await chromium.launch({channel:binding.channel,headless:binding.channel==="chrome",args:["--no-proxy-server"]});
  const trace = {binding, origin, platform: process.platform, os_version: release(),
    headed: binding.channel === "msedge", entry:"/admin/?as=internal-auditor#/audit/evidence",checks:[]};
  try {
    const inputs = JSON.parse(readFileSync("audit-inputs.json", "utf8"));
    for(const width of widths) for (const id of ["UC-20-A-E01", "change", "field", "normal"]) {
      const page = await browser.newPage({viewport:{width,height:900},locale:"zh-TW",timezoneId:"Asia/Taipei",serviceWorkers:"block"});
      page.setDefaultTimeout(timeout);
      const check = {width,steps:[],writes:[],shots:[],id};
      check.active = ({change:"UC-20-A-E02", field:"UC-20-B-E02", normal:"UC-20-A-N01"})[id] ?? id;
      trace.checks.push(check);
      recordWrites(page, check.writes);
      await page.route("**/*",route=>{
        const req=route.request(), url=new URL(req.url());
        return url.origin===origin && (req.method()==="GET" || (req.method()==="POST" && url.pathname.startsWith(api)))
          ? route.continue():route.abort();
      });
      try {
        await audit(page,trace,check,actors,inputs);
        check.result ??= "passed";
      } catch(e) {
        check.result="failed";
        check.error = e.stack;
        check.category = e.code === "ERR_ASSERTION" ? "assertion" : "tool";

        console.error(check.stage,e.stack);
        const file = id + "-" + width + "-failure.png";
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
let observe, verifyReload;
if(import.meta.url===pathToFileURL(process.argv[1]).href) await main();

async function closeCase(page, check, {enter, exchange, base, workspace, version, actors, scope, inputs}, plan) {
  const {tab, send} = controls(page, workspace, exchange, base);
  const offset = [1280,1440,1600].indexOf(check.width)*3;
  const [proof, dispatch, receipt] = inputs.assets.slice(offset,offset+3);
  await tab("S20.2");
  const ids = plan.samples.map(row => row.id);
  const paper = await send("新增底稿", "/workpapers", 201, 6, {
    title:"核對三種結果", procedure:"逐筆核對原始快照", conclusion:"三筆原件已比對，需強化覆核", sample:ids,
  });
  assert.deepEqual(paper.body.workpapers[0].sample_ids, ids);
  await version(7);
  await show(page, check, workspace, "S20.2：證據齊備");
  const details = workspace.locator("#audit-paper-" + paper.body.workpapers[0].id);
  await details.locator("summary").click();
  await show(page, check, details, "三筆原件已比對，需強化覆核");
  check.active = "UC-20-C-N01";
  await tab("S20.3");
  const title = "合成覆核缺失" + check.width;
  const fields = {title, description:"缺交叉覆核", severity:"high", due:scope.period_end, owner:actors[owner].actor_id};
  const assigned = await send("指派分級缺失", "/findings", 201, 7, {...fields, paper:paper.body.workpapers[0].id});
  const finding = assigned.body.findings[0];
  const path = "/findings/" + finding.id;
  await version(8);
  await enter(owner);
  await workspace.locator("summary").filter({hasText:title}).click();
  assert.equal(await button(workspace, "提交獨立複查").count(), 0);
  const day = finding.created_at.slice(0,10);
  const sent = await send("提交改善證據", path + "/remediation", 200, 8, {
    summary:"已落實交叉覆核", evidence:"抽查覆核紀錄", root_cause:"缺第二人檢查",
    corrective_actions:"逐筆雙人覆核", evidence_asset_ids:proof, control_period_start:day, control_period_end:day,
  });
  const submission = sent.body.finding.submissions[0];
  assert.equal(sent.body.finding.state, "submitted");
  await workspace.getByText("已提交改善證據，等候指定內稽複查。").waitFor();
  // New upstream event on the sampled subject after the real submission.
  const fresh = {id:"ffffffff-ffff-ffff-ffff-ffffffff" + check.width.toString(16).padStart(4,"0"), occurred_at:new Date().toISOString()};
  assert.ok(Date.parse(fresh.occurred_at) > Date.parse(submission.at));
  writeFileSync("audit-fresh.json", JSON.stringify(fresh));
  await enter(reviewer);
  await tab("S20.3");
  const panel = workspace.locator("#audit-finding-" + finding.id);
  await panel.locator("summary").click();
  const closed = await send("提交獨立複查", path + "/review", 200, 9,
    {decision:"close", note:"新事件已核實", recheck_sample_ids:fresh.id});
  assert.equal(closed.request.submission_sha256, submission.sha256);
  assert.equal(closed.body.findings[0].state, "closed");
  await version(10);
  await show(page, check, workspace, "S20.3：缺失皆已結案");
  await enter(lead);
  await tab("S20.3");
  const issued = await send("留存董事會報告", "/reports", 201, 10, {note:"合成正式報告"});
  assert.equal(issued.body.state, "reported");
  await version(11);
  await show(page, check, workspace, "報告 SHA-256");
  const summary = workspace.locator("summary").filter({hasText:"董事會／申報回執"});
  await summary.click();
  for (const [i, label] of ["送件","收件"].entries()) {
    const reference = "SYN-" + check.width + "-" + i;
    const saved = await send("董事會登錄"+label, "/report-deliveries", 201, 11+i,
      {reference,asset_id:[dispatch,receipt][i]});
    assert.equal(saved.request.report_sha256, issued.body.report.report_sha256);
    await version(12+i);
    await show(page, check, workspace, "已"+label+" · SYN-");
  }
  check.active = "S20.3";
  await panel.locator("summary").click();
  const again = await send("建立再發關聯缺失", path + "/recurrence", 201, 13, {...fields,title:"合成再發"});
  assert.deepEqual(again.body.findings[0], closed.body.findings[0]);
  assert.equal(again.body.findings[1].related_finding_id, finding.id);
  assert.deepEqual(again.body.report_history[0], issued.body.report);
  await version(14);
  await show(page, check, workspace, "S20.3：已結案後再發");
  const next = workspace.locator("#audit-finding-" + again.body.findings[1].id);
  await next.locator("summary").click();
  await show(page, check, next, "再發關聯前次缺失");
}
