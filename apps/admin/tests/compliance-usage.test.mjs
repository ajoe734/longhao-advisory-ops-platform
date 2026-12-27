// S18.1, S18.2 and S18.3. The production App against the composed application.
// jsdom has no layout engine, so this proves behavior and wording at the 1440x900
// viewport setting, not pixels. Pixels need the hosted or Windows browser run.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { webcrypto } from "node:crypto";
import { createInterface } from "node:readline";
import test, { after } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { build } from "vite";

const admin = new URL("../", import.meta.url);
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "App" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

const bridge = spawn("python3", [fileURLToPath(new URL("compliance_bridge.py", import.meta.url))], {
  cwd: fileURLToPath(new URL("../../../", import.meta.url)), stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: ".:apps/api/src", PYTHONDONTWRITEBYTECODE: "1", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
});
const replies = [];
createInterface({ input: bridge.stdout }).on("line", line => replies.shift()?.resolve(JSON.parse(line)));
bridge.on("exit", code => replies.splice(0).forEach(reply => reply.reject(new Error("bridge ended " + code))));
after(() => { bridge.stdin.end(); });
function ask(message) {
  const reply = Promise.withResolvers();
  replies.push(reply);
  bridge.stdin.write(JSON.stringify(message) + "\n");
  return reply.promise;
}

const base = "/api/v1/compliance";
let serial = 0;
const fresh = text => `${text} ${++serial}`;
const identities = Object.fromEntries(JSON.parse((await ask({ method: "GET", path: "/internal/platform/dev-identities", headers: {} })).body)
  .items.map(item => [item.key, item]));

// Someone else's request, outside the page under test.
async function send(actor, path, body, version) {
  const headers = { Authorization: identities[actor].authorization, "Content-Type": "application/json", "Idempotency-Key": webcrypto.randomUUID() };
  if (version) headers["If-Match"] = `"${version}"`;
  const reply = await ask({ method: body ? "POST" : "GET", path, headers, body: body && JSON.stringify(body) });
  const value = JSON.parse(reply.body);
  assert.ok(reply.status < 300, `${path} ${reply.status} ${reply.body}`);
  return value;
}
const upload = async (actor, content) => (await send(actor, "/internal/platform/world/assets",
  { label: "合成附件", classification: "internal", content })).asset_id;
const channel = fact => send("platform-admin", "/internal/platform/world/compliance-channel", fact);
const review = id => send("internal-auditor", `${base}/materials/${id}/usage-review`);
const exact = row => ({ revision: row.revision, revision_sha256: row.revision_sha256 });

const content = "合成素材內文。模擬績效不代表未來表現。";
async function submitted(extra = {}) {
  const title = fresh("合成素材");
  let view = await send("marketing", base + "/materials", {
    title, purpose: "advertisement", audience: "prospects", channel: "website", service_scope: "existing_services",
    valid_from: "2025-01-01T00:00:00Z", valid_until: "2099-12-31T00:00:00Z",
    source_ref: "campaign-synthetic", content_asset_id: await upload("marketing", content), ...extra });
  const path = `${base}/materials/${view.id}`;
  view = await send("marketing", path + "/submissions", exact(view.versions[0]), 1);
  return { title, view, path };
}
async function approved(extra = {}) {
  let { title, view, path } = await submitted(extra);
  view = await send("compliance-reviewer", path + "/decisions", { ...exact(view.versions[0]), decision: "approve", reason: "合成核准",
    evidence_asset_id: await upload("compliance-reviewer", fresh("合成核准依據")) }, 2);
  return { title, view, path };
}
async function used(item, placement_ref, cost) {
  const row = item.view.versions[0];
  item.view = await send("marketing", item.path + "/uses", { ...exact(row), purpose: row.purpose, audience: row.audience, channel: row.channel,
    placement_ref, evidence_asset_id: await upload("marketing", fresh("合成使用快照")), cost_twd_cents: cost,
    opportunities: 4, conversions: 1 }, item.view.version);
}

async function login(t, actor) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://example.invalid/admin/?as=${actor}#/compliance`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  Object.assign(window, { innerWidth: 1440, innerHeight: 900, TextEncoder });
  Object.defineProperty(window.crypto, "subtle", { value: webcrypto.subtle });
  const { document } = window;
  const writes = [], hooks = {};
  window.confirm = () => true;
  window.scrollTo = () => {};
  window.fetch = async (url, init = {}) => {
    const headers = Object.fromEntries(new Headers(init.headers));
    const method = init.method ?? "GET";
    if (hooks.fail?.(String(url), method)) return new Response("{}", { status: 503 });
    if (method !== "GET") writes.push({ url: String(url), headers, body: JSON.parse(init.body) });
    const reply = await ask({ method, path: String(url), headers, body: init.body });
    if (hooks.lose?.(String(url), method)) { hooks.lose = undefined; throw new TypeError("connection lost"); }
    if (method === "POST" && String(url).endsWith("/uses") && hooks.changeUseReply) {
      const material = JSON.parse(reply.body);
      hooks.changeUseReply(material.uses.at(-1));
      reply.body = JSON.stringify(material);
    }
    if (hooks.changeReviewReply && reply.status === 200) {
      const body = JSON.parse(reply.body);
      const view = body.result ?? body;
      if (view.deviations) hooks.changeReviewReply(String(url), view);
      reply.body = JSON.stringify(body);
    }
    if (method === "GET" && hooks.omitPolicyField && String(url).endsWith("/policies")) {
      const board = JSON.parse(reply.body);
      delete board[hooks.omitPolicyField];
      reply.body = JSON.stringify(board);
    }
    if (method === "GET" && hooks.missingPreview === String(url)) {
      const material = JSON.parse(reply.body);
      material.versions.at(-1).content = "";
      reply.body = JSON.stringify(material);
    }
    return new Response(reply.body, { status: reply.status, headers: reply.headers });
  };
  t.after(() => window.close());
  window.eval(script);
  const find = selector => document.querySelector(selector);
  const text = (selector = ".compliance-workspace") => find(selector)?.textContent ?? "";
  const buttons = () => [...document.querySelectorAll(".compliance-workspace button")];
  const button = label => buttons().find(item => typeof label === "string" ? item.textContent.trim() === label : label.test(item.textContent));
  async function until(check, what = check) {
    for (let i = 0; i < 1500; i++) {
      const found = check();
      if (found) return found;
      await delay(10);
    }
    assert.fail(`No match for ${what} — ${text()}`);
  }
  const seen = (value, selector) => until(() => text(selector).includes(value), value);
  const press = async label => (await until(() => { const item = button(label); return item && !item.matches(":disabled") && item; }, label)).click();
  async function submit(label, fields = {}) {
    const control = await until(() => { const item = button(label); return item && !item.matches(":disabled") && item; }, label);
    for (const [name, value] of Object.entries(fields)) {
      const input = control.form.elements.namedItem(name);
      assert.ok(input, `${label} ${name}`);
      input.value = value;
      assert.equal(input.value.replace(/\.000$/, ""), value, name);
    }
    assert.ok(control.form.checkValidity(), label);
    control.click();
  }
  const open = async title => {
    await press(new RegExp(`^${title} ·`));
    await until(() => find(".compliance-workspace pre") && find('[aria-label="實際使用與撤回"] h4') && !find('[data-state="loading"]'), "both projections");
  };
  const posts = suffix => writes.filter(item => item.url.endsWith(suffix));
  return { window, find, text, buttons, button, writes, hooks, until, seen, press, submit, open, posts };
}
const usage = '[aria-label="實際使用與撤回"]';
// The field drops whole-minute seconds by itself.
const taipei = at => new Date(at + 8 * 3_600_000).toISOString().slice(0, 19).replace(/:00$/, "");

// The datetime-local control records whole seconds. Wait for an observable second
// after the server's fact. Rounding the current second down can predate exposure.
async function afterObservation(iso) {
  const first = (Math.floor(Date.parse(iso) / 1000) + 1) * 1000;
  assert.ok(Number.isFinite(first) && first <= Date.now() + 1000);
  await delay(Math.max(0, first - Date.now()));
  return taipei(first);
}

test("S18.2 withdrawing opens tracked work, and each channel is confirmed for itself", async t => {
  const item = await approved();
  await channel({ kind: "publication", material_id: item.view.id, channel: "website", placement_ref: "home-banner",
    audience: "prospects", purpose: "advertisement", content });
  await used(item, "home-banner", 1200);
  await used(item, "partner-page", 300);
  const home = "網站／home-banner", partner = "網站／partner-page";

  const boss = await login(t, "compliance-supervisor");
  await boss.open(item.title);
  assert.match(boss.text(usage), /使用相符/);
  assert.match(boss.text(usage), /通路內容未核對/);
  assert.match(boss.text(), /內部撤回不會停止通路/);
  await boss.submit("撤回核准版", { reason: "合成撤回原因", evidence: fresh("合成撤回依據") });
  await boss.seen("待撤回 2 · 結果未知 0 · 已確認停止 0", usage);
  assert.match(boss.text(usage), /暫停新增使用。內部撤回不等於通路已停止/);
  assert.match(boss.text(), /v1 內部核准已撤回/);
  assert.equal(boss.posts("/takedowns").length, 0);

  const maker = await login(t, "marketing");
  await maker.open(item.title);

  // The reply to a takedown request is lost. The original key is looked up and nothing is sent again.
  maker.hooks.lose = url => url.endsWith("/takedowns");
  await maker.submit(`發起止用：${home}`, { reason: "合成止用原因" });
  await maker.until(() => maker.button("查詢原筆"));
  assert.ok(maker.text(usage).includes(maker.posts("/takedowns")[0].headers["idempotency-key"]));
  assert.ok(maker.button(`發起止用：${partner}`).matches(":disabled"));
  await maker.press("查詢原筆");
  await maker.seen("原命令已確認提交", usage);
  await maker.seen("待撤回 1 · 結果未知 1 · 已確認停止 0", usage);
  assert.equal(maker.posts("/takedowns").length, 1);
  assert.equal(maker.button(`發起止用：${home}`), undefined);
  assert.match(maker.text(usage), /此通路可能仍在曝光/);

  // Another window asked the other channel first. The page must show that request, not add another one.
  let state = await review(item.view.id);
  const [open] = state.deviations;
  const second = open.targets.find(target => target.placement_ref === "partner-page");
  await send("marketing", `${item.path}/usage-review/takedowns`, { case_id: open.id, target_id: second.id, reason: "另一視窗已送出" }, state.version);
  await maker.submit(`發起止用：${partner}`, { reason: "同時送出的原因" });
  await maker.press("比較差異");
  await maker.press("捨棄原輸入，查看新版");
  await maker.seen("另一視窗已送出", usage);
  assert.equal(maker.button(`發起止用：${partner}`), undefined);
  assert.ok(!maker.text(usage).includes("同時送出的原因"));

  const first = open.targets.find(target => target.placement_ref === "home-banner");
  await channel({ kind: "takedown", request_id: first.takedown.request_id,
    channel: "website", placement_ref: "home-banner", outcome: "stopped" });
  await maker.submit(`查原撤回結果：${home}`);
  await maker.seen("待撤回 0 · 結果未知 1 · 已確認停止 1", usage);
  await maker.submit(`查原撤回結果：${partner}`);
  await maker.seen("查無停止回執", usage);
  assert.match(maker.text(usage), /待撤回 0 · 結果未知 1 · 已確認停止 1/);
  assert.equal(maker.button("複驗結案"), undefined);

  // Nobody who asked for the stop may verify it. The reviewer took no part so far.
  const checker = await login(t, "compliance-reviewer");
  await checker.open(item.title);
  await checker.submit("證據不足，轉事故處理", { reason: "合成回執不足" });
  await checker.seen("尚無事故受理回執，本案維持未結", usage);
  const transfer = (await review(item.view.id)).deviations[0].escalation;
  const incident = webcrypto.randomUUID();
  await channel({ kind: "incident_accepted", material_id: item.view.id, escalation_id: transfer.id, incident_id: incident });
  await checker.press("查詢事故受理與活動支出");
  await checker.seen(`UC-21 已受理 · 事故 ${incident}`, usage);
  assert.equal(checker.posts("/escalations").length, 1);
  assert.match(checker.text(usage), /待撤回 0 · 結果未知 1 · 已確認停止 1/);
  assert.equal(checker.button("複驗結案"), undefined);
  await checker.submit(`保存人工核驗：${partner}`, { stopped_at: taipei(Date.parse(second.last_observed_at) - 1000),
    reason: "合成無效時間", evidence: fresh("合成核驗畫面") });
  await checker.seen("停止時間不能早於最後一次看到上線的時間", usage);
  await checker.submit(`保存人工核驗：${partner}`, { stopped_at: await afterObservation(second.last_observed_at), reason: "合成人工核驗", evidence: fresh("合成核驗畫面") });
  await checker.seen("待撤回 0 · 結果未知 0 · 已確認停止 2", usage);
  assert.match(checker.text(usage), /人工核驗/);
  const [early, manual] = checker.posts("/takedown-verifications");
  assert.ok(Date.parse(early.body.stopped_at) < Date.parse(second.last_observed_at));
  assert.ok(Date.parse(manual.body.stopped_at) > Date.parse(second.last_observed_at));
  assert.equal(checker.button("複驗結案"), undefined);
  await checker.submit("保存申報判斷", { requirement: "required", basis: "合成逐案判斷" });
  await checker.seen("欠申報回執", usage);
  assert.equal(checker.button("複驗結案"), undefined);
  await checker.submit("保存申報判斷", { requirement: "required", basis: "合成逐案判斷", receipt: fresh("合成申報回執") });
  await checker.seen("申報判斷：已有申報回執", usage);
  assert.equal(checker.button("複驗結案"), undefined, "the verifier cannot also close");

  await boss.press("重新載入");
  await boss.submit("複驗結案", { reason: "合成複驗結論", evidence: fresh("合成複驗依據") });
  await boss.seen("2 個使用位置均已確認停止", usage);
  assert.doesNotMatch(boss.text(usage), /暫停新增使用/);
  state = await review(item.view.id);
  assert.equal(state.deviations.length, 1);
  assert.equal(state.deviations[0].state, "closed");
  assert.equal(state.uses.length, 2);

  const auditor = await login(t, "internal-auditor");
  await auditor.open(item.title);
  assert.match(auditor.text(usage), /已結案/);
  assert.equal(auditor.find(usage).querySelectorAll("button, input, textarea").length, 0);
});

test("S18.2 a rewritten page is not a qualified use, and an outage is not zero use", async t => {
  const item = await approved();
  await channel({ kind: "publication", material_id: item.view.id, channel: "website", placement_ref: "rewritten",
    audience: "public", purpose: "advertisement", content: "合成改文：保證獲利。" });
  const maker = await login(t, "marketing");
  await maker.open(item.title);
  assert.match(maker.text(usage), /已成功讀取，目前沒有使用紀錄/);
  assert.match(maker.text(), /目前可用版 v1 · 有效期內/);
  await maker.submit("記錄 v1 合成使用", { placement: "rewritten", evidence: fresh("合成快照"), cost: "500", opportunities: "0", conversions: "0" });
  await maker.seen("通路實際內容與核准版不符。已保存為止用案件", ".compliance-workspace");
  await maker.seen("差異：內容改文、受眾", usage);
  assert.match(maker.text(usage), /保證獲利/);
  assert.equal(maker.button("記錄 v1 合成使用"), undefined);
  assert.match(maker.text(usage), /尚無內容相符的使用可計算/);
  const blocked = () => {
    assert.doesNotMatch(maker.text(), /可用(?:版)? v1|尚無使用證據|目前沒有使用紀錄/);
    assert.match(maker.button(new RegExp("^" + item.title + " ·")).textContent, /核准 v1 · 有效期內/);
    assert.match(maker.text(), /目前核准版 v1 · 有效期內 · 暫停新增使用/);
  };
  blocked();

  maker.hooks.fail = url => url.endsWith("/usage-review");
  await maker.press("重新載入");
  await maker.seen("屬於缺資料，不代表未上線或已停止", usage);
  assert.doesNotMatch(maker.text(usage), /目前沒有使用紀錄|已確認停止/);
  await maker.until(() => maker.find(".compliance-workspace pre") && maker.button(new RegExp("^" + item.title + " ·")));
  blocked();
  maker.hooks.fail = undefined;
  await maker.press("重新讀取使用紀錄");
  await maker.seen("差異：內容改文、受眾", usage);
  assert.doesNotMatch(maker.text(usage), /缺資料/);
  blocked();
  assert.equal(maker.posts("/uses").length, 1);
});

test("S18.2 a matching use is confirmed by someone else after its filing judgement", async t => {
  const item = await approved();
  await used(item, "late-page", 700);
  await channel({ kind: "publication", material_id: item.view.id, channel: "website", placement_ref: "late-page",
    audience: "prospects", purpose: "advertisement", content });
  const checker = await login(t, "compliance-reviewer");
  await checker.open(item.title);
  assert.equal(checker.button("確認實際使用：網站／late-page"), undefined);
  await checker.submit("重新核對實際內容：網站／late-page");
  await checker.seen("網站／late-page · 使用相符 · 未確認", usage);
  await checker.submit("保存申報判斷", { requirement: "not_required", basis: "合成逐案判斷" });
  await checker.submit("確認實際使用：網站／late-page", { reason: "合成確認結論", evidence: fresh("合成確認證據") });
  await checker.seen("網站／late-page · 使用相符 · 已確認", usage);
  assert.match(checker.text(usage), /NT\$ 7\.00/);
});

test("S18.1 a claim without a source cannot be approved and the return names it", async t => {
  const title = fresh("合成宣稱稿");
  const maker = await login(t, "marketing");
  await maker.press("新增素材");
  await maker.submit("建立素材草稿", { title, purpose: "advertisement", channel: "website", source_ref: "campaign-claims", content,
    claim_0_text: "pool 年化報酬 18%", claim_0_kind: "performance", claim_0_basis: "pool",
    valid_from: "2026-01-01T00:00", valid_until: "2099-12-31T00:00" });
  await maker.submit("送審 v1");
  await maker.seen("待法遵覆核");
  const checker = await login(t, "compliance-reviewer");
  await checker.open(title);
  assert.match(checker.text(), /核准停用：仍有宣稱缺少可信來源/);
  assert.match(checker.text(), /pool 年化報酬 18% · 績效宣稱 · pool 績效 · 來源 未提供/);
  const choices = checker.button("提交覆核決定").form.elements.namedItem("decision");
  assert.deepEqual([...choices.options].map(option => option.value), ["return"]);
  await checker.submit("提交覆核決定", { reason: "合成退修", evidence: fresh("合成退修依據") });
  await checker.seen("退回須至少指出一項具體問題");
  assert.deepEqual(checker.writes, []);
  await checker.submit("提交覆核決定", { finding_0_claim: "0",
    finding_0_location: "第 1 段", finding_0_category: "missing_evidence", finding_0_comment: "請附 pool 研究來源" });
  await checker.seen("宣稱 1 · 第 1 段 · 缺證 · 請附 pool 研究來源");

  await checker.until(() => checker.button(new RegExp(`^${title} · v1 · 退回補正`)), "the reloaded queue");
  const views = checker.find(".compliance-workspace select");
  const show = async view => {
    views.value = view;
    views.dispatchEvent(new checker.window.Event("change", { bubbles: true }));
    await delay(20);
    return !!checker.button(new RegExp(`^${title} ·`));
  };
  assert.deepEqual([await show("returned"), await show("approved"), await show("all")], [true, false, true]);

  await maker.press("重新載入");
  await maker.submit("建立補正版", { claim_0_source: "research:synthetic-pool", claim_0_as_of: "2026-11-30", content: content + "\n合成新增說明。" });
  await maker.submit("送審 v2");
  await maker.seen("最新版 v2 · 待法遵覆核");
  await checker.press("重新載入");
  await checker.seen("與前版不同：內容、宣稱與績效來源");
  assert.deepEqual([...checker.window.document.querySelectorAll(".compliance-workspace ins")].map(item => item.textContent), ["合成新增說明。"]);
  assert.equal(checker.find(".compliance-workspace del"), null);
  await checker.submit("提交覆核決定", { decision: "approve", reason: "合成核准", evidence: fresh("合成核准依據"),
    filing: "not_required", filing_basis: "合成逐案判斷" });
  await checker.seen("目前核准版 v2 · 有效期內");
  assert.equal(checker.button("記錄 v2 合成使用"), undefined);
  assert.match(checker.text(), /送件／備查判斷：不需要 · 合成逐案判斷/);
});

test("S18.3 an approval waits for its prerequisites and names who owes them", async t => {
  const line = ui => [...ui.window.document.querySelectorAll(".compliance-workspace section > details")]
    .find(item => item.textContent.startsWith("服務契約"));
  const enter = async actor => {
    const ui = await login(t, actor);
    await ui.press("制度版本");
    await ui.until(() => line(ui));
    return ui;
  };
  const owner = await enter("contract-supervisor");
  // The responsible role prepares only the contract, once for each of the two services.
  assert.equal(owner.buttons().filter(item => item.textContent === "建立制度版本並送審").length, 2);
  await owner.submit("建立制度版本並送審", { summary: "合成契約修訂", applicability: "合成新訂閱", impact: "合成影響", filing_note: "合成送件",
    document: fresh("合成契約"), source_type: "product_decision", source_ref: "decision-synthetic",
    ...Object.fromEntries(["policy", "contract", "disclosure", "permission", "rule", "training"].flatMap(area => [
      [`${area}_affected`, area === "contract" ? "yes" : "no"], [`${area}_reference`, "UC-18"], [`${area}_detail`, "合成逐項判斷"]])) });
  await owner.until(() => /前置未完成.*必要訓練證據 · 責任 法遵審查員.*申報回執/.test(line(owner).textContent));
  const [{ body }] = owner.posts("/policies/versions");
  assert.deepEqual(body.change_source, { type: "product_decision", ref: "decision-synthetic" });
  assert.equal(body.applies, true);
  assert.deepEqual(body.impacts.map(item => item.area), ["policy", "contract", "disclosure", "permission", "rule", "training"]);

  const boss = await enter("compliance-supervisor");
  await boss.submit("提交制度覆核", { decision: "approve", reason: "合成核定", evidence: fresh("合成核定依據") });
  await boss.seen("已核定，前置未齊，尚未生效。");
  assert.match(line(boss).textContent, /現行合成適用版 · 尚無核准版本/);
  assert.match(line(boss).textContent, /已核定但尚未生效。目前沒有適用版本/);
  assert.equal(boss.button("查核前置並標為合成生效"), undefined);

  await owner.press("重新載入");
  await owner.submit("補生效前置", { training: fresh("合成訓練"), filing: fresh("合成回執"), note: "合成補件" });
  await owner.seen("已補件。須由未參與準備者查核後才生效。");
  assert.equal(owner.button("查核前置並標為合成生效"), undefined);
  boss.hooks.omitPolicyField = "open_items";
  await boss.press("重新載入");
  await boss.seen("合成補件");
  assert.equal(boss.button("查核前置並標為合成生效"), undefined);
  assert.equal(boss.posts("/activations").length, 0);
  assert.match(boss.text(), /缺少生效前置清單/);
  boss.hooks.omitPolicyField = undefined;
  await boss.press("重新載入");
  boss.hooks.lose = url => url.endsWith("/activations");
  await boss.submit("查核前置並標為合成生效", { reason: "合成前置查核", evidence: fresh("合成查核依據") });
  await boss.press("查詢原筆");
  await boss.seen("原命令已確認提交");
  assert.match(line(boss).textContent, /現行合成適用版 · v1 · 合成核准/);
  assert.equal(boss.posts("/activations").length, 1);
  assert.match(boss.text(), /公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉/);
});

test("a half-filled group is refused before anything is sent, and the rest of the form stays", async t => {
  const item = await approved({ purpose: "event", channel: "event" });
  const maker = await login(t, "marketing");
  await maker.open(item.title);
  const label = "記錄 v1 合成使用";
  const held = await afterObservation(item.view.versions[0].effective_at);
  await maker.submit(label, { placement: "hall-a", evidence: fresh("合成現場照片"), cost: "900", opportunities: "0", conversions: "0",
    held_at: held, speaker_0_name: "合成講者" });
  await maker.seen("活動開始與結束時間須一併填寫");
  await maker.submit(label, { ended_at: held });
  await maker.seen("出席人數須填寫");
  await maker.submit(label, { attendees: "12" });
  await maker.seen("講者 1 的姓名與資格識別碼須一併填寫");
  assert.deepEqual(maker.writes, []);
  await maker.submit(label, { speaker_0_ref: "synthetic-license-1" });
  await maker.seen("已保存使用回執");
  await maker.seen("講者 合成講者 · 資格 synthetic-license-1", usage);
  assert.match(maker.text(usage), /出席 12 人 · 同意聯絡 0 人/);
  assert.match(maker.text(usage), /尚無 UC-15 支出憑證/);
  const [actual] = (await review(item.view.id)).uses;
  const allocation = { kind: "activity_expense", material_id: item.view.id, use_id: actual.id, source_ref: actual.source_ref,
    voucher_id: webcrypto.randomUUID(), amount_twd_cents: 780, allocation_version: 1 };
  await channel(allocation);
  await maker.press("查詢事故受理與活動支出");
  await maker.seen("與登錄成本不符", usage);
  assert.ok(maker.text(usage).includes(allocation.voucher_id));
  await channel({ ...allocation, allocation_version: 2, amount_twd_cents: 900 });
  await maker.press("查詢事故受理與活動支出");
  await maker.seen("分攤版次 v2 · 活動實支 NT$ 9.00 · 與登錄成本相符", usage);
  assert.equal(maker.posts("/uses").length, 1);

  const checked = await approved();
  const editor = await login(t, "marketing");
  await editor.open(checked.title);
  const dates = { valid_from: "2026-01-01T00:00", valid_until: "2099-12-31T00:00" };
  await editor.submit("建立補正版", { ...dates, claim_2_source: "research:synthetic" });
  await editor.seen("宣稱 3 缺少宣稱文字");
  assert.deepEqual(editor.writes, []);
  // Made before the page asked for a period. It cannot be sent for review until one is declared.
  const undated = await send("marketing", checked.path + "/versions", { title: checked.title, purpose: "advertisement", audience: "prospects",
    channel: "website", service_scope: "existing_services", source_ref: "campaign-synthetic",
    content_asset_id: await upload("marketing", content) }, checked.view.version);
  await editor.press("重新載入");
  await editor.seen("此版未填有效期，不能送審");
  assert.equal(editor.button(`送審 v${undated.versions.length}`), undefined);
  await editor.submit("建立補正版", { claim_2_source: "research:synthetic", claim_2_text: "合成服務說明", claim_2_kind: "service_fact", ...dates });
  await editor.submit("送審 v3");
  await editor.seen("最新版 v3 · 待法遵覆核");

  const checker = await login(t, "compliance-reviewer");
  await checker.open(checked.title);
  const decide = "提交覆核決定";
  await checker.submit(decide, { decision: "approve", reason: "合成核准", evidence: fresh("合成依據"), filing: "required" });
  await checker.seen("送件判斷與判斷依據須一併填寫");
  await checker.submit(decide, { filing_basis: "合成逐案判斷", finding_0_location: "第 1 段" });
  await checker.seen("問題 1 的頁次與修正要求須一併填寫");
  await checker.submit(decide, { finding_0_comment: "合成修正要求" });
  await checker.seen("退修問題只能隨退回送出");
  assert.deepEqual(checker.writes, []);

  const owner = await login(t, "contract-supervisor");
  await owner.press("制度版本");
  const propose = "建立制度版本並送審";
  await owner.submit(propose, { summary: "合成修訂", applicability: "合成適用", impact: "合成影響", filing_note: "合成送件",
    document: fresh("合成契約"), source_type: "regulation", source_ref: "" });
  await owner.seen("變更來源與來源識別碼須一併填寫");
  await owner.submit(propose, { source_ref: "notice-1", rule_affected: "yes", rule_reference: "", rule_detail: "合成判斷" });
  await owner.seen("規則影響的判斷、文件與說明須一併填寫");
  await owner.submit(propose, { rule_reference: "UC-18", existing_contracts: "合成舊約", in_flight_cases: "" });
  await owner.seen("舊契約與在途案件的適用版本須一併填寫");
  await owner.submit(propose, { source_type: "", source_ref: "", in_flight_cases: "合成在途案件" });
  await owner.seen("請先指定變更來源與來源識別碼");
  assert.deepEqual(owner.writes, []);
});

test("S18.2 an event use without its session and speakers cannot be confirmed", async t => {
  const item = await approved({ purpose: "event", channel: "event" });
  await channel({ kind: "publication", material_id: item.view.id, channel: "event", placement_ref: "hall-b",
    audience: "prospects", purpose: "event", content });
  await used(item, "hall-b", 100);
  const checker = await login(t, "compliance-reviewer");
  await checker.open(item.title);
  await checker.submit("保存申報判斷", { requirement: "not_required", basis: "合成逐案判斷" });
  await checker.seen("申報判斷：已判斷無須申報", usage);
  assert.match(checker.text(usage), /使用相符/);
  assert.match(checker.text(usage), /未登錄活動場次與講者，無法核對資格，不能確認使用/);
  assert.equal(checker.button("確認實際使用：活動現場／hall-b"), undefined);
});

test("S18.2 直接進入實際使用、依場次篩選並帶同一份素材回到審查", async t => {
  const item = await approved();
  await used(item, "in-review", 125);
  const maker = await login(t, "marketing");
  await maker.until(() => maker.button("廣告與活動素材"));
  assert.ok(maker.button("實際使用與撤回"), "法遵工作區缺少實際使用入口");
  await maker.press("實際使用與撤回");
  await maker.seen("選取素材以核對通路、活動及撤回結果");
  await maker.open(item.title);
  const reviewPane = maker.find(usage);
  const record = maker.button("記錄 v1 合成使用").form;
  assert.equal(reviewPane.compareDocumentPosition(record) & maker.window.Node.DOCUMENT_POSITION_FOLLOWING, 4);
  record.elements.namedItem("placement").value = "保留未送出位置";
  const filter = reviewPane.querySelector('select[aria-label="使用紀錄篩選"]');
  assert.ok(filter);
  filter.value = "activity";
  filter.dispatchEvent(new maker.window.Event("change", { bubbles: true }));
  await maker.seen("此篩選沒有符合的使用紀錄", usage);
  assert.equal(reviewPane.querySelector("[data-use]").hidden, true);
  await maker.press("廣告與活動素材");
  await maker.until(() => !reviewPane.querySelector("[data-use]").hidden);
  assert.equal(maker.button("記錄 v1 合成使用").form.elements.namedItem("placement").value, "保留未送出位置");
  assert.equal(maker.button(new RegExp("^" + item.title + " ·")).getAttribute("aria-pressed"), "true");
  assert.equal(maker.find(usage), reviewPane);
  assert.deepEqual(maker.writes, []);
});

test("S18.1 missing preview blocks approval until reload and future approval grants no use", async t => {
  const item = await submitted({ valid_from: "2099-01-01T00:00:00Z" });
  const checker = await login(t, "compliance-reviewer");
  checker.hooks.missingPreview = item.path;
  await checker.open(item.title);
  await checker.seen("內容未載入，請重新取得檔案。不能只憑標題核准。");
  const options = () => [...checker.button("提交覆核決定").form.elements.namedItem("decision").options].map(o => o.value);
  assert.deepEqual(options(), ["return"]);
  assert.deepEqual(checker.writes, []);
  checker.hooks.missingPreview = undefined;
  await checker.press("重新載入");
  await checker.seen(content, ".compliance-workspace pre");
  assert.deepEqual(options(), ["return", "approve"]);
  await checker.submit("提交覆核決定", { decision: "approve", reason: "覆核完整內文", evidence: fresh("合成核准依據") });
  await checker.seen("目前核准版 v1 · 尚未開始");
  assert.equal(checker.posts("/decisions").length, 1);
  const maker = await login(t, "marketing");
  await maker.open(item.title);
  assert.match(maker.button(new RegExp("^" + item.title + " ·")).textContent, /核准 v1 · 尚未開始/);
  assert.equal(maker.button("記錄 v1 合成使用"), undefined);
  assert.deepEqual(maker.writes, []);
});

test("S18.2 同意聯絡識別碼逐行去重，回執須保留原講者資格與每筆同意", async t => {
  const item = await approved({ purpose: "event", channel: "event" });
  const maker = await login(t, "marketing");
  await maker.open(item.title);
  const held = await afterObservation(item.view.versions[0].effective_at);
  for (const [place, change] of [
    ["hall-speaker", use => { use.activity.speakers[0].qualification_ref = "other-license"; }],
    ["hall-contact", use => { use.activity.consent_refs[0] = "other-contact"; }],
    ["hall-evidence", use => { use.consent_evidence = use.evidence; }],
  ]) {
    maker.hooks.changeUseReply = change;
    await maker.submit("記錄 v1 合成使用", {
      placement: place, evidence: fresh("合成活動紀錄"), cost: "600", opportunities: "0", conversions: "0",
      held_at: held, ended_at: held, attendees: "10", speaker_0_name: "合成講者", speaker_0_ref: "synthetic-license",
      consent_refs: "合成識別 A\n合成識別 A\n\n合成識別 B", consent_evidence: fresh("合成同意紀錄"),
    });
    await maker.until(() => maker.button("查詢原筆") || maker.text().includes("已保存使用回執"));
    const sent = maker.posts("/uses").at(-1);
    assert.deepEqual(sent.body.activity.consent_refs, ["合成識別 A", "合成識別 B"]);
    assert.ok(maker.button("查詢原筆"), place);
    assert.doesNotMatch(maker.text(), /已保存使用回執/);
    await maker.press("查詢原筆");
    await maker.seen("原命令已確認提交");
    assert.equal(maker.posts("/command-receipts:lookup").at(-1).body.idempotency_key, sent.headers["idempotency-key"]);
    await maker.seen(place, usage);
    assert.match(maker.text(usage), /出席 10 人 · 同意聯絡 2 人/);
  }
  assert.equal(maker.posts("/uses").length, 3);
  const saved = await review(item.view.id);
  assert.equal(saved.uses.length, 3);
  for (const use of saved.uses) {
    assert.equal(use.activity.speakers[0].qualification_ref, "synthetic-license");
    assert.deepEqual(use.activity.consent_refs, ["合成識別 A", "合成識別 B"]);
    assert.equal(use.consent_evidence.asset_id, use.activity.consent_evidence_asset_id);
  }
});

test("S18.2 人工核驗的停止時間、通路與位置須與原筆一致，錯置時只查原鍵", async t => {
  const item = await approved();
  await used(item, "manual-banner", 400);
  await send("compliance-supervisor", item.path + "/decisions", { ...exact(item.view.versions[0]), decision: "withdraw",
    reason: "合成撤回", evidence_asset_id: await upload("compliance-supervisor", fresh("合成證據")) }, item.view.version);
  const state = await review(item.view.id);
  const [opened] = state.deviations;
  const [target] = opened.targets;
  const ids = { case_id: opened.id, target_id: target.id };
  const path = item.path + "/usage-review";
  const pending = await send("marketing", path + "/takedowns", { ...ids, reason: "合成待核驗" }, state.version);
  const unknown = await send("marketing", path + "/takedown-checks", ids, pending.version);
  const checker = await login(t, "compliance-reviewer");
  await checker.open(item.title);
  // Only alter transport responses. The actual command, original receipt and read-back use the real API.
  checker.hooks.changeReviewReply = (url, view) => {
    if (url.endsWith("/takedown-verifications")) view.deviations[0].targets[0].takedown.receipt.stopped_at = target.last_observed_at;
  };
  await checker.submit("保存人工核驗：網站／manual-banner", {
    stopped_at: await afterObservation(target.last_observed_at), reason: "合成核驗結論", evidence: fresh("合成核驗畫面"),
  });
  await checker.until(() => checker.button("查詢原筆") || checker.text(usage).includes("已保存人工核驗證據"));
  assert.ok(checker.button("查詢原筆"), "錯誤停止時間不可作為核驗成功的依據");
  assert.doesNotMatch(checker.text(usage), /已保存人工核驗證據|已確認停止 1/);
  const [sent] = checker.posts("/takedown-verifications");
  for (const [suffix, change] of [
    ["/command-receipts:lookup", { channel: "email" }],
    ["/usage-review", { placement_ref: "other-banner" }],
  ]) {
    let changed = false;
    checker.hooks.changeReviewReply = (url, view) => {
      if (url.endsWith(suffix)) {
        Object.assign(view.deviations[0].targets[0], change);
        changed = true;
      }
    };
    await checker.press("查詢原筆");
    await checker.until(() => changed && (checker.button("查詢原筆") || checker.text(usage).includes("原命令已確認提交")));
    assert.ok(checker.button("查詢原筆"), suffix);
    assert.doesNotMatch(checker.text(usage), /原命令已確認提交|已確認停止 1|other-banner/);
  }
  checker.hooks.changeReviewReply = undefined;
  await checker.press("查詢原筆");
  await checker.seen("原命令已確認提交", usage);
  await checker.seen("待撤回 0 · 結果未知 0 · 已確認停止 1", usage);
  const saved = await review(item.view.id);
  assert.equal(saved.version, unknown.version + 1);
  const proof = saved.deviations[0].targets[0].takedown.receipt;
  assert.equal(new Date(proof.stopped_at).toISOString(), sent.body.stopped_at);
  assert.equal(proof.evidence.asset_id, sent.body.evidence_asset_id);
  assert.equal(checker.posts("/takedown-verifications").length, 1);
  assert.deepEqual(checker.posts("/command-receipts:lookup").map(post => post.body.idempotency_key),
    Array(3).fill(sent.headers["idempotency-key"]));
});

test("S18.3 缺負責文件範圍時只讀，重取後只開放本人負責的文件", async t => {
  const owner = await login(t, "contract-supervisor");
  owner.hooks.omitPolicyField = "owned_documents";
  await owner.press("制度版本");
  await owner.seen("責任職務");
  const editors = () => owner.buttons().filter(button => button.textContent === "建立制度版本並送審");
  assert.equal(editors().length, 0);
  assert.match(owner.text(), /缺少負責文件範圍/);
  owner.hooks.omitPolicyField = undefined;
  await owner.press("重新載入");
  await owner.until(() => editors().length === 2);
  for (const editor of editors()) assert.match(editor.closest("details").textContent, /^服務契約/);
  assert.deepEqual(owner.writes, []);
});

test("S18.3 F2 空白來源和預設適用不得送出附件或提案", async t => {
  const owner = await login(t, "contract-supervisor");
  await owner.press("制度版本");
  const label = "建立制度版本並送審";
  const emptyImpacts = Object.fromEntries(["policy", "contract", "disclosure", "permission", "rule", "training"]
    .flatMap(area => ["affected", "reference", "detail"].map(key => [`${area}_${key}`, ""])));
  await owner.submit(label, { summary: "合成修訂", applicability: "合成適用", impact: "合成影響", filing_note: "合成送件",
    document: fresh("合成契約"), source_type: "", source_ref: "", ...emptyImpacts });
  await owner.until(() => owner.writes.length || owner.text().includes("請先指定變更來源與來源識別碼"));
  assert.equal(owner.writes.length, 0);
  assert.equal(owner.button(label).form.elements.summary.value, "合成修訂");
  await owner.submit(label, { source_type: "regulation", source_ref: "synthetic-rule" });
  await owner.seen("請逐項確認六類影響");
  assert.equal(owner.writes.length, 0);
  await owner.submit(label, { applies: "no", applicability: "   " });
  await owner.seen("請填寫適用判斷與理由");
  assert.equal(owner.writes.length, 0);
  const reason = "合成通知僅涉未提供之服務";
  await owner.submit(label, { applicability: reason });
  await owner.seen("已送交法遵主管。");
  const [{ body }] = owner.posts("/policies/versions");
  assert.deepEqual(body.change_source, { type: "regulation", ref: "synthetic-rule" });
  assert.equal(body.applies, false);
  assert.equal(body.applicability, reason);
  assert.equal(body.impacts, undefined);
  const boss = await login(t, "compliance-supervisor");
  await boss.press("制度版本");
  await boss.submit("提交制度覆核", { decision: "approve", reason: "確認不適用", evidence: fresh("合成核定") });
  await boss.seen("不適用（留存理由）");
  assert.ok(boss.text().includes(reason));
});

test("S18.3 F2 缺六項退回後移除來源仍只能退修，保留兩版與原收據", async t => {
  const owner = "contract-supervisor", supervisor = "compliance-supervisor";
  const path = base + "/policies";
  const selector = { service_scope: "dedicated_member_portfolio", document: "contract" };
  const body = { ...selector, change_summary: "合成退修契約", applicability: "合成適用", system_impact: "合成評估",
    filing_note: "合成送件", document_asset_id: await upload(owner, fresh("合成契約")),
    training_asset_id: await upload(owner, fresh("合成訓練")), filing_receipt_asset_id: await upload(owner, fresh("合成回執")) };
  for (const proposal of [{ ...body, change_source: { type: "product_decision", ref: "synthetic-18" }, applies: true }, body]) {
    const board = await send(owner, path);
    await send(owner, path + "/versions", proposal, board.version);
    const boss = await login(t, supervisor);
    await boss.press("制度版本");
    const label = "提交制度覆核";
    const form = (await boss.until(() => boss.button(label))).form;
    const line = form.closest("details");
    line.open = true;
    assert.deepEqual([...form.elements.decision.options].map(option => option.value), ["return"]);
    if (!proposal.change_source) assert.match(line.textContent, /缺少變更來源，請退回補正/);
    for (const area of ["制度", "契約", "揭露", "權限", "規則", "訓練"]) assert.ok(line.textContent.includes(area + "影響尚未判斷"), area);
    boss.hooks.lose = url => url.endsWith("/decisions");
    await boss.submit(label, { decision: "return", reason: "請補來源與影響", evidence: fresh("合成退回") });
    await boss.press("查詢原筆");
    await boss.seen("原命令已確認提交");
    assert.equal(boss.posts("/decisions").length, 1);
    assert.equal(boss.posts("/decisions")[0].body.decision, "return");
  }
  const line = (await send(owner, path)).lines.find(item => item.document === selector.document && item.service_scope === selector.service_scope);
  assert.deepEqual(line.versions.map(row => [row.state, row.effective_at]), [["returned", null], ["returned", null]]);
});

// Built HTML, CSS and JS with the same in-process HTTP application as the DOM suite.
test("UC-18 · 1440×900 繁中 · 核准範圍、權限、撤回未知及原鍵恢復、制度核定", {
  skip: process.env.GITHUB_ACTIONS === "true" || process.env.COMPLIANCE_SCREENSHOTS
    ? false : "needs hosted Chrome or Windows acceptance",
  timeout: 180_000,
}, async t => {
  const { chromium } = await import("playwright");
  const { execFileSync } = await import("node:child_process");
  const { join } = await import("node:path");
  const sha = execFileSync("git", ["rev-parse", "HEAD"], { cwd: admin, encoding: "utf8" }).trim();
  const origin = "https://uc18.invalid";
  const viewport = { width: 1440, height: 900 };
  const item = await approved();
  await channel({ kind: "publication", material_id: item.view.id, channel: "website", placement_ref: "screen-18",
    audience: "prospects", purpose: "advertisement", content });
  await used(item, "screen-18", 850);
  const browser = await chromium.launch({ channel: "chrome" });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport, locale: "zh-TW", timezoneId: "Asia/Taipei" });
  const writes = [], errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname.startsWith("/admin/")) {
      const asset = url.pathname.slice("/admin/".length) || "index.html";
      return route.fulfill({ path: fileURLToPath(new URL("dist/" + asset, admin)) });
    }
    const method = request.method(), path = url.pathname + url.search;
    if (method !== "GET") writes.push(path);
    const response = await ask({ method, path, headers: request.headers(), body: request.postData() ?? undefined });
    // Lose the response after commit. The page must recover by lookup without issuing a second stop.
    if (path.endsWith("/takedowns") && method === "POST") {
      assert.equal(response.status, 200);
      return route.abort("failed");
    }
    delete response.headers["content-length"];
    return route.fulfill(response);
  });
  const workspace = page.locator(".compliance-workspace");
  const button = name => workspace.getByRole("button", { name, exact: true });
  const seen = text => workspace.getByText(text).first().waitFor();
  async function open(actor) {
    await page.goto(origin + "/admin/?as=" + actor + "#/compliance");
    await workspace.getByRole("button", { name: new RegExp("^" + item.title + " ·") }).click();
    await workspace.locator(usage + " h4").first().waitFor();
  }
  async function capture(label, target) {
    await target.scrollIntoViewIfNeeded();
    const sizes = await workspace.evaluate(node => [document.documentElement, node]
      .map(element => [element.scrollWidth, element.clientWidth]));
    t.diagnostic(JSON.stringify({ sha, label, viewport, sizes }));
    for (const [width, available] of sizes) assert.ok(width <= available + 1, label);
    if (process.env.COMPLIANCE_SCREENSHOTS) {
      await page.screenshot({ path: join(process.env.COMPLIANCE_SCREENSHOTS, sha, label + ".png") });
    }
  }
  await open("internal-auditor");
  await seen("目前核准版 v1 · 有效期內");
  for (const name of ["新增素材", "撤回核准版", "記錄 v1 合成使用", "提交覆核決定"]) {
    assert.equal(await button(name).count(), 0, name);
  }
  assert.deepEqual(writes, []);
  await capture("S18.1-auditor", workspace.locator("pre").first());
  await send("compliance-supervisor", item.path + "/decisions", { ...exact(item.view.versions[0]), decision: "withdraw",
    reason: "合成撤回", evidence_asset_id: await upload("compliance-supervisor", fresh("合成證據")) }, item.view.version);
  await open("marketing");
  await button("實際使用與撤回").click();
  const stop = button("發起止用：網站／screen-18");
  await stop.locator("xpath=ancestor::form").locator('[name="reason"]').fill("合成停止曝光");
  await stop.click();
  await button("查詢原筆").waitFor();
  await capture("S18.2-unknown", button("查詢原筆"));
  await button("查詢原筆").click();
  await seen("原命令已確認提交");
  await seen("待撤回 0 · 結果未知 1 · 已確認停止 0");
  assert.equal(writes.filter(path => path.endsWith("/takedowns")).length, 1);
  assert.equal(writes.filter(path => path.endsWith("/command-receipts:lookup")).length, 1);
  await capture("S18.2-recovered", button("查原撤回結果：網站／screen-18"));
  await button("制度版本").click();
  await seen("公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉");
  assert.equal(await button("提交制度覆核").count(), 0);
  await capture("S18.3-policy", workspace.getByText("制度版本與公司核定", { exact: true }));
  assert.deepEqual(errors, []);
});
