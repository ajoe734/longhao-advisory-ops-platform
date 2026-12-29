// Hosted UC-11. The verifier replays these predicates over the original observations.
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve, win32 } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual as same } from "node:util";

const origin = "https://opportunity.invalid";
const board = "/crm/worklists";
const source = code => "/api/v1/crm/sources/" + code;
const detail = id => "/crm/opportunities/" + id;
const endpoint = id => "/api/v1" + detail(id) + "/source-case";
const manager = "sales-supervisor", checker = "sales-supervisor-2";
const list = '[aria-label="機會來源清單"]', panel = '[aria-label="機會詳情與聯絡結果"]';
const rule = 'article[aria-label="規則 v2"]', contact = '[aria-label="聯絡結果"]';
const save = "儲存聯絡結果", preview = "預覽可分派名單", generate = "產生名單並公平分派";
const trial = "試算這個版本", edit = "修改草稿", offer = "提出固定報價", assess = "送需求評估";
const other = "另一視窗已記錄", mine = "明天再撥", later = "客戶約定下週再談";
const need = "客戶希望每月說明研究", mistake = "客戶只索取簡章";
const shot = (name, scope, text, controls = {}) => ({ name, scope, text, controls });
const spec = (screen, state, code, shots, writes = []) => ({ screen, state, code, shots, writes });
const draft = shot("draft", rule, ["v2・草稿", "尚未生效，名單不會派給業務"], { [trial]: true, [edit]: true });
const recorded = "record_outcome";
const submit = ["draft", "simulate", "submit"];
// Commands are ordered. A prefix distinguishes a deliberate direct negative probe.
export const plan = {
  normal: spec("S11.1", "正常", "S01", [
    shot("normal", list, ["可分派 6 筆、排除或暫緩 0 筆", "全部 6", "待派 6", "生效規則 v1"], { [generate]: true }),
    shot("opened", panel, ["待聯絡", "新客有效留資", "來源事件 1 筆"]),
  ], ["generate"]),
  empty: spec("S11.1", "無候選", "S03", [
    shot("empty", list, ["本次規則沒有符合者", "資料時點", "不能繞過條件補名單", "全部 0"], { 查看排除原因: true, [generate]: "absent" }),
  ]),
  outage: spec("S11.1", "資料載入失敗", "S01", [
    shot("outage", list, ["來源尚未更新，候選數不可計算", "待派 不可計算"], { 重新載入: true, [preview]: false }),
    shot("restored", list, ["可分派 6 筆", "待派 6"], { [preview]: true, [generate]: true }),
  ]),
  policy: spec("S11.1", "規則尚未核定", "S07", [
    shot("policy", list, ["僅可檢視試算名單，不會分派", "政策參數待公司核定，只可試算", "合成來源批次"], { [preview]: false, [generate]: "absent" }),
  ], ["probe:generate:409"]),
  stop: spec("S11.1", "聯絡限制", "S01", [
    shot("stop", "dialog[open]", ["客戶要求停止聯絡", "排除條件", "未通過", "評估時點"]),
    shot("suppressed", list, ["可分派 5 筆、排除或暫緩 1 筆", "待派 5"]),
  ], ["generate"]),
  pending: spec("S11.2", "待聯絡", "S03", [
    shot("denied", '[data-state="denied"]', ["此資源超出你的授權範圍", "請洽授權人員接手"], { [save]: "absent" }),
    shot("pending", panel, ["待聯絡", "這次要確認：合成提問", "開啟本頁不算已聯絡", "可聯絡依據"], { [save]: true, [offer]: false, [assess]: false }),
  ], ["generate", "probe:record_outcome:403"]),
  waiting: spec("S11.2", "等客戶回覆", "S03", [
    shot("waiting", panel, ["等客戶回覆", "約定時間", later, "到時回到本案，不另建機會"], { [save]: true }),
    shot("assessment", panel, ["已送需求評估", "尚未完成目標服務再評估，不能報價"], { [offer]: false }),
    shot("quote", panel, ["已提出固定報價", "由客戶在申辦流程確認"], { [offer]: false }),
  ], ["generate", recorded, recorded, "request_assessment", "recommend"]),
  complaint: spec("S11.2", "原服務問題未解", "S03", [
    shot("complaint", panel, ["原服務問題未解", "處理中", "先交客服完成原服務"], { [save]: "absent", [offer]: false }),
    shot("resolved", panel, ["原問題已處理，待客戶確認仍有需求", "已結案"], { [save]: true, [offer]: false }),
  ], ["generate"]),
  declined: spec("S11.2", "不適合／拒絕", "S03", [
    shot("declined", panel, ["已終止", "本次目標因「客戶拒絕」結束", "原服務與原契約不受影響"], { [save]: "absent", [offer]: "absent" }),
  ], ["generate", "close_failed"]),
  conflict: spec("S11.2", "多人同時更新", "S03", [
    shot("conflict", panel, ["他人已修改此物件", "你的草稿仍保留", other + "（已變更）"], { [save]: false, 重新套入仍有效內容: true }),
    shot("reapplied", panel, ["聯絡結果", other], { [save]: true }),
    shot("unknown", panel, ["結果未知", "確認未成立前不可重送", "查詢沿用原操作編號"], { [save]: false, 檢查結束機會: false, 查詢原筆: true }),
    shot("recovered", panel, [mine, "聯絡紀錄", other], { [save]: true, 查詢原筆: "absent" }),
  ], ["generate", recorded, "record_outcome:412", recorded, recorded]),
  draft: spec("S11.3", "草案", "S01", [
    draft, shot("trial", rule, ["試算結果・", "僅供審閱，沒有分派，也沒有聯絡客戶"], { 送規則覆核: true }),
  ], ["draft", "simulate"]),
  purpose: spec("S11.3", "資料用途不符", "S03", [
    shot("purpose", rule, ["資料用途不符", "投資獲利：獲利資料未核准用於篩選業務機會", "移除欄位"], { [trial]: false }),
    shot("removed", rule, ["v2・草稿", "尚未生效"], { [trial]: true }),
  ], ["draft", "probe:simulate:409", "revise"]),
  sample: spec("S11.3", "抽樣不合格", "S01", [
    shot("sample", rule, ["抽樣不合格", mistake, "請規則負責人修訂草稿"], { [edit]: true }),
    shot("revised", rule, ["v2・草稿", "尚未生效"], { [trial]: true, 送規則覆核: "absent" }),
  ], [...submit, "probe:approve:409", "revise"]),
  approved: spec("S11.3", "核准生效", "S01", [
    shot("submitted", rule, ["已送覆核", "提出人不能核定自己的版本"], { 核准生效排程: "absent" }),
    shot("scheduled", rule, ["v2・已核准，待生效", "尚無批次"]),
    shot("approved", rule, ["首個批次", "v2・生效中", "改版不改舊批次", "查看歷史結果"]),
    shot("history", ".screen", ["只顯示規則 v2 的原批次"]),
  ], [...submit, "probe:approve:403", "approve", "generate"]),
};

const hash = data => createHash("sha256").update(data).digest("hex");
const uuid = value => typeof value === "string" && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/.test(value);
const seller = role => role === "sales" || role === "sales-2";
const parse = value => { try { return JSON.parse(value); } catch { return null; } };
const unique = values => new Set(values).size === values.length;
const assigned = rows => rows.filter(row => row.reason === "assigned" && uuid(row.opportunity_id));
const readySix = rows => rows.length === 6 && rows.every(row => row.reason === "eligible" && row.rule_number === 1);


class MissingFixture extends Error {}
class ProductFailure extends Error {}

// A fresh, process-local world per state. Never persist Authorization or identity responses.
export async function backend(trace, python) {
  const child = spawn(python, ["-B", fileURLToPath(new URL("run_opportunity.py", import.meta.url)), "bridge"], {
    stdio: ["pipe", "pipe", "inherit"], env: { ...process.env, PYTHONUTF8: "1" },
  });
  const done = new Promise(resolve => child.once("close", resolve));
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let pending = Promise.resolve(), error;
  child.on("error", e => { error = e; });
  child.stdin.on("error", e => { error = e; });
  const send = message => {
    const response = pending.then(async () => {
      if (error) throw error;
      child.stdin.write(JSON.stringify(message) + "\n");
      const next = await lines.next();
      if (next.done) throw new Error("UC11 fixture exited before responding");
      return JSON.parse(next.value);
    });
    pending = response.catch(() => {});
    return response;
  };
  const close = async () => {
    await pending;
    child.stdin.end();
    if (await done !== 0 || error) throw error ?? new Error("UC11 fixture stopped");
  };
  const identities = "/internal/platform/dev-identities";
  let people;
  try {
    const result = await send({ path: identities, method: "GET", headers: {}, body: null });
    people = parse(result.raw)?.items;
    if (!people?.length) throw new MissingFixture("缺少合成角色");
  } catch (e) {
    child.stdin.end();
    await done;
    throw e;
  }
  const person = key => {
    const row = people.find(p => p.key === key);
    if (!row) throw new MissingFixture("合成角色不存在 " + key);
    return row;
  };
  async function http(via, path, method, headers, body) {
    if (!path.startsWith("/api/v1/")) return send({ path, method, headers, body });
    const actor = people.find(p => p.authorization === headers.authorization);
    const row = {
      via, path, method, body, role: actor?.key ?? null, actor: actor?.actor_id ?? null, roles: actor?.roles ?? [],
      match: headers["if-match"] ?? null, key: headers["idempotency-key"] ?? null,
    };
    trace.calls.push(row);
    const response = await send({ path, method, headers, body });
    Object.assign(row, response);
    return row;
  }
  return {
    close, http,
    owner(id) {
      const who = people.find(p => p.actor_id === id);
      if (!who || !seller(who.key)) throw new ProductFailure("分派沒有業務承辦");
      return who.key;
    },
    async control(control, ...args) {
      const { value } = await send({ control, args });
      trace.inputs.push({ control, args, value });
      return value;
    },
    async probe(role, path, body, version) {
      const headers = { authorization: person(role).authorization, "content-type": "application/json" };
      if (body) Object.assign(headers, { "if-match": '"' + version + '"', "idempotency-key": randomUUID() });
      const result = await http("probe", path, body ? "POST" : "GET", headers, body ? JSON.stringify(body) : null);
      return parse(result.raw);
    },
  };
}

function wire(page, api, trace) {
  const dist = resolve("apps/admin/dist");
  page.setDefaultTimeout(12000);
  page.on("pageerror", err => trace.errors.push(err.message));
  page.on("requestfailed", req => trace.failures.push({
    path: new URL(req.url()).pathname, method: req.method(), key: req.headers()["idempotency-key"] ?? null,
    error: req.failure()?.errorText,
  }));
  return page.route("**/*", async route => {
    const req = route.request(), url = new URL(req.url());
    try {
      if (url.origin !== origin) throw new Error("Unexpected external request");
      if (url.pathname.startsWith("/admin/")) {
        return await route.fulfill({ path: join(dist, url.pathname.slice(7) || "index.html") });
      }
      const result = await api.http("ui", url.pathname + url.search, req.method(), req.headers(), req.postData());
      if (trace.drop && req.method() === "POST" && url.pathname === endpoint(trace.object)) {
        trace.drop = false;
        result.lost = true; // Lose the answer only AFTER the real command returned.
        return await route.abort("connectionfailed");
      }
      await route.fulfill({ status: result.status, headers: result.headers, body: result.raw });
    } catch (e) {
      trace.toolErrors.push(String(e));
      await route.abort().catch(() => {});
    }
  });
}

const button = (root, name) => root.getByRole("button", { name, exact: true });
const click = (root, name) => button(root, name).click();
const see = (root, text) => root.getByText(text, { exact: false }).first().waitFor();
const taipei = days => new Date(Date.now() + (days * 24 + 8) * 3600000).toISOString().slice(0, 16);

async function capture(page, trace, out, name) {
  const target = plan[trace.id].shots.find(s => s.name === name);
  const area = page.locator(target.scope);
  for (const text of target.text) await see(area, text);
  const anchor = area.getByText(target.text[0]).first();
  await page.evaluate(() => document.fonts.ready.then(() => true));
  await anchor.evaluate(el => el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" }));
  const visible = await anchor.evaluate(el => {
    const { x, y, width, height } = el.getBoundingClientRect();
    return { x, y, width, height, text: el.innerText,
      exposed: el.contains(document.elementFromPoint(x + width / 2, y + height / 2)) };
  });
  const dom = await area.evaluate((el, contact) => ({
    text: el.innerText, route: location.hash.slice(1), role: document.querySelector(".identity select")?.value,
    language: navigator.language, lang: document.documentElement.lang, zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    viewport: [innerWidth, innerHeight, devicePixelRatio],
    sizes: [document.documentElement, document.querySelector(".screen")].map(n => [n.scrollWidth, n.clientWidth]),
    buttons: [...el.querySelectorAll("button")].filter(b => b.getClientRects().length).map(b => [b.innerText.trim(), !b.disabled]),
    links: [...el.querySelectorAll("a")].map(a => a.getAttribute("href")),
    draft: el.querySelector(contact + ' input:not([type])')?.value ?? null,
    panels: document.querySelectorAll('[aria-label="機會詳情與聯絡結果"]').length,
  }), contact);
  const file = trace.id + "-" + name + ".png";
  const png = await page.screenshot({ path: join(out, file), animations: "disabled" });
  trace.shots.push({ name, scope: target.scope, through: trace.calls.length, ...dom, visible, file, sha256: hash(png) });
}

async function execute(page, api, trace, out, newPage) {
  const { id } = trace, spec = plan[id], code = spec.code, path = source(code);
  const open = (role, route = board, tab = page) => tab.goto(origin + "/admin/?as=" + role + "#" + route);
  const take = name => capture(page, trace, out, name);
  const area = page.locator(list), form = page.locator(contact), article = page.locator(rule);
  const view = () => api.probe(manager, path);
  const lastPost = () => parse(trace.calls.findLast(row => row.method === "POST")?.raw);
  async function dispatch() {
    await click(area, preview);
    await click(area, generate);
    await see(page, "已處理 ");
    const rows = lastPost()?.decisions;
    if (!rows) throw new ProductFailure("未取得分派結果");
    return rows;
  }
  if (spec.screen === "S11.2") trace.customer = await api.control("member", "online");
  if (id === "outage") {
    await view();
    await api.control("feed", true);
  }
  if (id === "policy") await api.control("undecided", code);
  if (id === "stop") {
    const customer = (await view())?.preview?.[0]?.customer_id;
    if (!customer) throw new MissingFixture("缺少可停止聯絡的來源事件");
    await api.control("stop", customer);
  }
  await open(manager);
  await see(area, "S01 新客留資");
  if (code !== "S01") {
    const tab = code === "S03" ? "S03 線上升標準" : "S07 客戶主動提出";
    await click(page, tab);
    await see(area, tab);
  }
  if (spec.screen === "S11.1") {
    if (id === "empty") return take(id);
    if (id === "policy") {
      await take(id);
      await api.probe(manager, path + "/generations", { number: 1 }, 1);
      return view();
    }
    if (id === "outage") {
      await take(id);
      await api.control("feed", false);
      await click(area, "重新載入");
      await click(area, preview);
      return take("restored");
    }
    if (id === "stop") {
      await click(area, "查看排除原因");
      const dialog = page.locator("dialog[open]");
      await click(dialog, /客戶要求停止聯絡/);
      await take(id);
      await click(dialog, "關閉");
    }
    await click(area, preview);
    await take(id === "stop" ? "suppressed" : id);
    await click(area, generate);
    await see(page, "已處理 ");
    if (id === "stop") return view();
    await click(area, "全部 6");
    const link = area.locator('a[href^="#/crm/opportunities/"]').first();
    trace.object = (await link.getAttribute("href")).split("/").at(-1);
    await link.click();
    return take("opened");
  }
  if (spec.screen === "S11.2") {
    const assignment = (await dispatch()).find(row => row.customer_id === trace.customer);
    if (!assignment?.opportunity_id) throw new ProductFailure("合成會員未獲正確分派");
    trace.object = assignment.opportunity_id;
    const seller = api.owner(assignment.owner_id), route = detail(trace.object), resource = endpoint(trace.object);
    const read = () => api.probe(seller, resource);
    if (id === "pending") {
      const outsider = seller === "sales" ? "sales-2" : "sales";
      await open(outsider, route);
      await take("denied");
      await api.probe(outsider, resource, { action: recorded, outcome: "unreachable", next_step: mine }, 1);
    }
    if (id === "complaint") trace.case = await api.control("complaint", trace.customer);
    await open(seller, route);
    if (id === "pending") await take(id);
    if (id === "complaint") {
      await take(id);
      await api.control("solve", trace.case);
      await page.reload();
      await take("resolved");
    }
    if (id === "declined") {
      await page.locator('select[name="reason"]').selectOption("declined");
      await click(page, "檢查結束機會");
      await click(page, "確認結束本次機會");
      await take(id);
    }
    const fill = async (root, outcome, next) => {
      await root.locator("select").first().selectOption(outcome);
      await root.getByLabel(/^下一步/).fill(next);
    };
    if (id === "waiting") {
      await fill(form, "deferred", later);
      await form.getByLabel(/^約定再接洽時間/).fill(taipei(7));
      await click(form, save);
      await take(id);
      await page.reload();
      await see(page.locator(panel), later);
      await fill(form, "interested", assess);
      await form.getByLabel(/^聯絡時間/).fill(taipei(0));
      await form.getByLabel(/^通路/).selectOption("phone");
      await form.locator("textarea").fill(need);
      await click(form, save);
      await click(page, assess);
      await take("assessment");
      await api.control("reassess", "online", "standard");
      await page.reload();
      await click(page, offer);
      await take("quote");
    }
    if (id === "conflict") {
      await fill(form, "unreachable", mine);
      const second = await newPage();
      await open(seller, route, second);
      await fill(second.locator(contact), "unreachable", other);
      await click(second.locator(contact), save);
      await see(second.locator(panel), other);
      await click(form, save);
      await click(page, "比較差異");
      await take(id);
      await click(page, "重新套入仍有效內容");
      await page.locator(contact + " button:enabled").waitFor();
      await take("reapplied");
      trace.drop = true;
      await click(form, save);
      await take("unknown");
      await click(page, "查詢原筆");
      await button(page, "查詢原筆").waitFor({ state: "hidden" });
      await take("recovered");
    }
    return read();
  }

  await click(page, "建立下一版草稿");
  const draftForm = page.locator('form.m10-source-form');
  await draftForm.locator('[name="effective_from"]').fill(taipei(2));
  const profit = draftForm.locator('[value="portfolio_profit"]');
  if (id === "purpose") await profit.check();
  await click(draftForm, "儲存草稿");
  await see(article, "v2・草稿");
  const deny = (role, action) => api.probe(role, path + "/rules", { action, number: 2 }, lastPost().revision);
  if (id === "purpose") {
    await take(id);
    await deny(manager, "simulate");
    await click(article, edit);
    await profit.uncheck();
    await click(draftForm, "儲存修改");
    await article.getByText("資料用途不符").waitFor({ state: "hidden" });
    await take("removed");
    return view();
  }
  if (id === "draft") await take(id);
  await click(article, trial);
  if (id === "draft") {
    await take("trial");
    return view();
  }
  const sample = article.locator('[aria-label="抽樣與送覆核"]');
  await sample.locator("select").first().selectOption(id === "sample" ? "misjudged" : "valid");
  if (id === "sample") await sample.locator("input").first().fill(mistake);
  await sample.locator("textarea").fill("合成人工核對");
  await click(sample, "送規則覆核");
  if (id === "sample") {
    await take(id);
    await deny(checker, "approve");
    await click(article, edit);
    await click(draftForm, "儲存修改");
    await take("revised");
    return view();
  }
  await take("submitted");
  await deny(manager, "approve");
  await open(checker);
  await click(article, "核准生效排程");
  await take("scheduled");
  trace.event = await api.control("next_batch", lastPost().effective_from);
  await page.reload();
  await see(area, "生效規則 v2");
  await dispatch();
  await take("approved");
  await article.getByText("查看歷史結果").click();
  await take("history");
}
