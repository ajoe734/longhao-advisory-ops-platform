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
// Number of submitted commands visible at each capture (including direct negative probes).
// A valid response or screenshot from another stage cannot stand in for this step.
const stage = {
  normal: 0, opened: 1, empty: 0, outage: 0, restored: 0, policy: 0, stop: 0, suppressed: 0,
  denied: 1, pending: 2, waiting: 2, assessment: 4, quote: 5, complaint: 1, resolved: 1, declined: 2,
  conflict: 3, reapplied: 3, unknown: 4, recovered: 5,
  draft: 1, trial: 2, purpose: 1, removed: 3, sample: 3, revised: 5,
  submitted: 3, scheduled: 5, approved: 6, history: 6,
};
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

// A substring like "已處理" also matches a permanently visible rule
// explanation. Wait for both the exact HTTP exchange and its React receipt.
export async function submitGeneration(page, area, path) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === origin + path + "/generations" && r.request().method() === "POST"),
    click(area, generate),
  ]);
  const rows = parse(await response.text())?.decisions;
  if (response.status() !== 201 || !Array.isArray(rows)) throw new ProductFailure("分派回應缺少結果或狀態錯誤");
  const count = rows.filter(r => r.opportunity_id).length;
  await page.getByText("已處理 " + rows.length + " 筆，分派 " + count + " 筆。", { exact: true }).waitFor();
  await see(area, "已分派 " + count + " 筆");
  return rows;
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
    return submitGeneration(page, area, path);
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
    await submitGeneration(page, area, path);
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

// A request is successful only in the expected order, on the right resource,
// with the actual identity selected by the application and the expected CAS.
function commands(spec, trace, posts) {
  const keys = [], path = source(spec.code);
  let revision = 1, version = 1;
  if (posts.length !== spec.writes.length) return false;
  return posts.every((row, index) => {
    const { req, res } = row;
    const action = req.action ?? "generate", generation = action === "generate";
    const isCase = [recorded, "close_failed", "request_assessment", "recommend"].includes(action);
    const success = generation ? 201 : 200;
    const signature = (row.via === "ui" ? "" : "probe:") + action + (row.status === success ? "" : ":" + row.status);
    const replay = trace.id === "conflict" && index === 4;
    const stale = trace.id === "conflict" && index === 2;
    const expected = isCase ? version - Number(stale || replay) : revision;
    if (signature !== spec.writes[index] || row.match !== '"' + expected + '"' || !row.key ||
        !uuid(row.key.replace(/^crm-source:/, "")) || keys.includes(row.key) !== replay) return false;
    keys.push(row.key);
    if (isCase) {
      if (row.path !== endpoint(trace.object) || !seller(row.role)) return false;
    } else {
      const approver = (action === "approve" && row.status !== 403) || (generation && trace.id === "approved");
      if (row.role !== (approver ? checker : manager) || row.path !== path + (generation ? "/generations" : "/rules") ||
          req.number !== (generation && trace.id !== "approved" ? 1 : 2)) return false;
    }
    if (row.status !== success) return res.status === row.status && !!res.code;
    if (row.headers["idempotency-replayed"] !== String(replay)) return false;
    if (isCase) {
      if (!replay) version++;
      if (res.opportunity.id !== trace.object || res.opportunity.version !== version || res.opportunity.owner_id !== row.actor) return false;
    } else if (!generation) {
      if (action !== "draft") revision++;
      if (res.revision !== revision || res.number !== 2 || row.actor !== (action === "approve" ? res.checker_id : res.maker_id)) return false;
    }
    return row.headers.etag === '"' + (isCase ? version : revision) + '"';
  });
}

function target(trace, spec, expected, shot, calls) {
  if (!shot || shot.name !== expected.name || shot.scope !== expected.scope ||
      shot.file !== trace.id + "-" + expected.name + ".png" || !/^[0-9a-f]{64}$/.test(shot.sha256)) return false;
  const { x, y, width, height, text, exposed } = shot.visible;
  const object = expected.scope === panel || expected.name === "denied";
  const history = expected.name === "history";
  const route = history ? "/crm/funnel?source=S01&rule=2" : object ? detail(trace.object) : board;
  const path = object ? endpoint(trace.object) : source(spec.code) + (history ? "/cohorts" : "");
  const role = spec.screen === "S11.2" ? seller(shot.role) :
    shot.role === (["scheduled", "approved", "history"].includes(expected.name) ? checker : manager);
  const observed = calls.slice(0, shot.through);
  const read = observed.findLast(row => row.via === "ui" && row.method === "GET" && row.path === path);
  if (!role || shot.route !== route || !Number.isInteger(shot.through) || shot.through < 1 || shot.through > calls.length ||
      observed.filter(row => row.method === "POST").length !== stage[expected.name] || read?.role !== shot.role ||
      read.status !== (expected.name === "denied" ? 403 : 200)) return false;
  return shot.language === "zh-TW" && shot.lang === "zh-Hant" && shot.zone === "Asia/Taipei" &&
    same(shot.viewport, [1440, 900, 1]) && shot.sizes.length === 2 && shot.sizes.every(([w, client]) => client > 0 && w <= client + 1) &&
    exposed === true && width > 0 && height > 0 && x >= 0 && y >= 0 && x + width <= 1441 && y + height <= 901 &&
    text.includes(expected.text[0]) && expected.text.every(phrase => shot.text.includes(phrase)) &&
    Object.entries(expected.controls).every(([label, state]) => same(shot.buttons.filter(([b]) => b === label),
      state === "absent" ? [] : [[label, state]]));
}

export function evaluate(trace) {
  const { id, shots, failures } = trace, spec = plan[id], checks = {};
  const check = (name, predicate) => {
    // Preserve the complete list of failed/missing observations on a partial run.
    try { checks[name] = predicate() === true; }
    catch (e) { if (!(e instanceof TypeError)) throw e; checks[name] = false; }
  };
  const calls = trace.calls.map(row => ({ ...row, req: parse(row.body), res: parse(row.raw) }));
  const posts = calls.filter(r => r.method === "POST");
  const path = source(spec.code);
  const reads = calls.filter(r => r.method === "GET" && r.path === path && r.role === manager);
  const views = reads.filter(r => r.via === "ui").map(r => r.res);
  const first = views[0], final = calls.at(-1)?.res;
  const result = index => posts.at(index).res;
  const request = index => posts.at(index).req;
  const shot = name => shots.find(s => s.name === name);
  const caseReads = calls.filter(r => r.method === "GET" && r.path === endpoint(trace.object));
  const shown = caseReads.filter(r => r.via === "ui" && r.status === 200).map(r => r.res);
  check("正式來源與角色", () => first.source === spec.code && first.configuration === "synthetic" &&
    calls.every(row => ["ui", "probe"].includes(row.via) && uuid(row.actor) && row.roles.includes(seller(row.role) ? "sales" : "sales_supervisor")
      && (row.path.startsWith("/api/v1/crm/") || (id === "approved" && row.path.startsWith("/api/v1/analytics/metrics?"))) && (!row.path.endsWith("/source-case") || row.path === endpoint(trace.object))
      && [manager, checker, "sales", "sales-2"].includes(row.role) && ["GET", "POST"].includes(row.method)
      && !!row.res && typeof row.raw === "string" && row.headers["content-type"].includes("json")
      && (row.method === "POST" || row.status === 200 || (id === "pending" && row.status === 403 && row.path === endpoint(trace.object)))
      && calls.every(other => (other.role === row.role) === (other.actor === row.actor))));
  check("操作順序、物件、版本與冪等鍵", () => commands(spec, trace, posts));
  check("請求失敗與畫面例外", () => !trace.errors.length && !trace.drop &&
    (id === "conflict" ? failures.length === 1 && failures[0].key === posts[3].key &&
      failures[0].method === "POST" && failures[0].path === posts[3].path && /CONNECTION_FAILED/i.test(failures[0].error) &&
      same(posts.filter(p => p.lost), [posts[3]]) : !failures.length && !calls.some(p => p.lost)));
  check("原圖清單", () => shots.length === spec.shots.length && unique(shots.map(s => s.sha256)) &&
    shots.every((s, i) => !i || shots[i - 1].through <= s.through));
  spec.shots.forEach((s, i) => check("畫面與操作元件 " + s.name, () => target(trace, spec, s, shots[i], calls)));

  if (spec.screen === "S11.2") {
    check("原案與承辦", () => {
      const [row] = assigned(result(0).decisions);
      return uuid(trace.object) && row.opportunity_id === trace.object && trace.customer === row.customer_id &&
        shown.length > 0 && [...shown, final].every(r => r.opportunity.id === trace.object &&
          r.opportunity.owner_id === row.owner_id && r.opportunity.customer_id === row.customer_id &&
          r.current_contract_id === row.current_contract_id && uuid(r.current_contract_id) && r.original_service_active) &&
        calls.at(-1) === caseReads.at(-1) && caseReads.at(-1).via === "probe" &&
        caseReads.every(r => r.status !== 200 || r.actor === row.owner_id && r.headers.etag === '"' + r.res.opportunity.version + '"');
    });
  }
  if (spec.screen === "S11.3") {
    check("草稿未派案", () => result(0).status === "draft" && first.active_rule === 1 && !first.decisions.length &&
      views.some(v => v.rules.at(-1).number === 2 && v.rules.at(-1).status === "draft" && !v.decisions.length));
    if (id !== "purpose") check("試算樣本不寫入分派", () => result(1).status === "simulated" &&
      result(1).simulation.candidates.length === 6 && views.some(v => v.rules.at(-1).status === "simulated" && !v.decisions.length));
  }
  switch (id) {
    case "normal":
      check("逐筆入選與分派", () => readySix(first.preview) && assigned(result(0).decisions).length === 6 &&
        unique(result(0).decisions.map(r => r.opportunity_id)) && first.preview.every(p =>
          p.checks.length > 0 && p.checks.every(c => c.passed) && result(0).decisions.some(d => d.signal_id === p.signal_id)));
      check("清單開啟同筆商機", () => shown[0].opportunity.id === trace.object &&
        result(0).decisions.some(r => r.opportunity_id === trace.object && r.customer_id === shown[0].opportunity.customer_id));
      break;
    case "empty":
      check("來源可用且無候選", () => first.feed_state === "ready" && first.assignable && !!first.as_of &&
        first.preview.length === 0 && first.decisions.length === 0);
      break;
    case "outage":
      check("無法載入不當作零筆", () => first.feed_state === "unavailable" && !shot("outage").text.includes("本次規則沒有符合者"));
      check("原批次恢復", () => reads[0].via === "probe" && readySix(views.at(-1).preview) &&
        views.at(-1).feed_state === "ready" && same(reads[0].res.preview.map(r => r.signal_id), views.at(-1).preview.map(r => r.signal_id)));
      break;
    case "policy":
      check("未核定禁止派案", () => !first.assignable && first.preview.length > 0 && first.blockers.includes("policy_parameters_pending")
        && result(0).code === "policy_parameters_pending" && final.source === spec.code && !final.decisions.length);
      break;
    case "stop":
      check("停止聯絡留存排除證據", () => {
        const blocked = first.preview.find(r => r.reason === "outreach_suppressed");
        return blocked.customer_id === trace.inputs.find(i => i.control === "stop").args[0] &&
          blocked.checks.some(c => c.code === "contact_limits" && c.passed === false) &&
          shot("stop").text.includes(blocked.customer_id.slice(0, 8)) && assigned(result(0).decisions).length === 5 &&
          final.decisions.some(r => r.signal_id === blocked.signal_id && r.reason === blocked.reason && !r.opportunity_id && !!r.evaluated_at);
      });
      break;
    case "pending":
      check("非承辦讀寫均拒絕", () => caseReads.some(r => r.via === "ui" && r.status === 403 &&
        r.res.code === "opportunity_not_owned" && r.actor === posts[1].actor && r.role === shot("denied").role) &&
        result(1).code === "opportunity_not_owned" && shot("denied").panels === 0 && shot("pending").role !== shot("denied").role);
      check("開案與拒絕無副作用", () => final.contacts.length === 0 && final.opportunity.version === 1 &&
        !!final.consent_evidence_id && shot("pending").text.includes(final.demand.summary));
      break;
    case "waiting":
      check("約定時間與重開原案", () => request(1).outcome === "deferred" && request(1).next_step === later &&
        Date.parse(request(1).next_step_due_at) === Date.parse(result(1).next_step_due_at) &&
        shown.some(r => r.next_step === later && r.opportunity.version === 2 && !!r.next_step_due_at));
      check("確認需求、再評估與報價", () => request(2).need_summary === need && request(2).channel === "phone" &&
        result(2).need_confirmed && result(3).assessment_requested_at && !result(3).allowed_actions.includes("recommend") &&
        !!result(4).recommended_at && final.recommended_at === result(4).recommended_at &&
        same(final.contacts.map(r => r.outcome), ["interested", "deferred"]) && final.opportunity.version === 5);
      break;
    case "complaint":
      check("未結案阻擋聯絡與報價", () => shown[0].outreach_exclusion === "service_restricted" &&
        shown[0].service_cases.some(r => r.id === trace.case && r.open) && shot(id).links.includes("#/support/" + trace.case) &&
        !shown[0].allowed_actions.includes("record_outcome") && !shown[0].allowed_actions.includes("recommend"));
      check("結案仍須再確認", () => final.outreach_exclusion === "need_reconfirmation_required" &&
        final.service_cases.some(r => r.id === trace.case && !r.open) && !final.recommended_at && !final.contacts.length);
      break;
    case "declined":
      check("只結束目標保留原契約", () => request(1).outcome === "declined" && result(1).failure_reason === "declined" &&
        final.opportunity.state === "lost" && final.failure_reason === "declined" && final.allowed_actions.length === 0);
      break;
    case "conflict": {
      const [, concurrent, stale, lost, replay] = posts;
      check("舊版寫入被拒並比較最新差異", () => concurrent.req.next_step === other && concurrent.res.opportunity.version === 2 &&
        stale.req.next_step === mine && stale.res.code === "stale_version" && stale.res.current_version === 2 &&
        shown.some(r => r.opportunity.version === 2 && r.next_step === other && r.contacts.length === 1));
      check("草稿保留、重套後才送", () => shot(id).draft === mine && shot("reapplied").draft === mine &&
        shot("unknown").draft === mine && shot("recovered").draft === "" && stale.body === lost.body &&
        calls.indexOf(lost) >= shot("reapplied").through && calls.indexOf(replay) >= shot("unknown").through);
      check("查原操作不重複寫入", () => lost.actor === replay.actor && lost.body === replay.body && lost.key === replay.key &&
        lost.match === replay.match && same(lost.res, replay.res) && final.opportunity.version === 3 &&
        same(final.contacts, lost.res.contacts) && same(final.contacts.map(c => c.next_step), [mine, other]));
      break;
    }
    case "draft":
      check("試算後仍為原版", () => final.active_rule === 1 && !final.decisions.length &&
        final.rules.at(-1).status === "simulated" && !final.rules.at(-1).checker_id);
      break;
    case "purpose":
      check("用途未核准阻擋試算", () => first.data_uses.some(r => r.field === "portfolio_profit" && !r.approved) &&
        request(0).data_fields.includes("portfolio_profit") && result(1).code === "data_use_not_approved");
      check("移除後回可試算草稿", () => !request(2).data_fields.includes("portfolio_profit") &&
        !final.rules.at(-1).data_fields.includes("portfolio_profit") && !shot("removed").text.includes("資料用途不符")
        && !final.decisions.length);
      break;
    case "sample":
      check("具名誤判與退回", () => {
        const [row] = result(2).sample_review.rows;
        return result(2).status === "sample_failed" && row.finding === "misjudged" && row.reason === mistake &&
          request(2).sample[0].signal_id === row.signal_id && shot(id).text.includes(row.customer_id.slice(0, 8)) &&
          result(3).code === "sample_review_required";
      });
      check("修訂清除過期樣本", () => result(4).status === "draft" && final.rules.at(-1).sample_review === null &&
        final.rules.at(-1).simulation === null && !final.decisions.length && !shot("revised").text.includes("抽樣不合格"));
      break;
    case "approved":
      check("禁止自批、另一主管核准", () => result(2).status === "submitted" && result(3).code === "maker_checker_violation" &&
        result(4).status === "approved" && result(4).maker_id === posts[0].actor && result(4).checker_id !== result(4).maker_id &&
        calls.some(r => r.role === checker && r.res.active_rule === 1 && r.res.rules.at(-1).status === "approved"));
      check("生效後首批與歷史分母", () => {
        const batch = result(5).decisions;
        return batch.some(r => r.signal_id === trace.event && r.rule_number === 2 && uuid(r.opportunity_id)) &&
          first.preview.length === 6 && first.preview.every(p => batch.some(r => r.signal_id === p.signal_id && r.rule_number === 1)) &&
          calls.some(r => r.role === checker && r.res.active_rule === 2 && !!r.res.rules.at(-1).first_batch_at) &&
          calls.some(r => r.path === path + "/cohorts" && [6, 1].every((count, i) =>
            r.res.cohorts.filter(c => c.rule_number === i + 1).reduce((sum, c) => sum + c.assigned, 0) === count));
      });
  }
  const missing = Object.keys(checks).filter(key => !checks[key]);
  const status = trace.toolErrors.length ? "tool_error" : trace.issue?.kind ?? (missing.length ? "failed" : "passed");
  return { id, screen: spec.screen, state: spec.state, status, checks,
    reason: trace.toolErrors.join(" / ") || trace.issue?.reason || missing.join("、") };
}

async function collect(out, python) {
  if (process.platform !== "win32" || process.env.GITHUB_ACTIONS !== "true") throw new Error("hosted Windows only");
  const meta = JSON.parse(readFileSync(join(out, "run.json"), "utf8"));
  const write = (id, data) => writeFileSync(join(out, id + ".json"), JSON.stringify(data, null, 2), { flag: "wx" });
  const { chromium } = createRequire(resolve("apps/admin/package.json"))("playwright");
  const browser = await chromium.launch({ channel: "msedge" });
  try {
    const cdp = await browser.newBrowserCDPSession();
    const args = await cdp.send("Browser.getBrowserCommandLine");
    const executable = win32.basename(args.arguments[0]).toLowerCase();
    await cdp.detach();
    if (executable !== "msedge.exe") throw new Error("Edge executable required");
    write("browser", { meta, executable, version: browser.version(), os: process.platform });
    for (const id of Object.keys(plan)) {
      const trace = { meta, id, calls: [], shots: [], inputs: [], failures: [], errors: [], toolErrors: [] };
      const pages = [];
      let api;
      async function newPage() {
        const tab = await browser.newPage({
          viewport: { width: 1440, height: 900 }, locale: "zh-TW", timezoneId: "Asia/Taipei", serviceWorkers: "block",
        });
        pages.push(tab);
        await wire(tab, api, trace);
        return tab;
      }
      try {
        api = await backend(trace, python);
        await execute(await newPage(), api, trace, out, newPage);
      } catch (e) {
        const kind = e instanceof MissingFixture ? "not_run" :
          e instanceof ProductFailure || (e.name === "TimeoutError" && e.message.startsWith("locator.") &&
            trace.calls.some(c => c.via === "ui" && c.status)) ? "failed" : "tool_error";
        trace.issue = { kind, reason: String(e).slice(0, 1500) };
        if (pages[0]) {
          await pages[0].screenshot({ path: join(out, id + "-failure.png"), timeout: 5000 })
            .catch(err => trace.toolErrors.push(String(err)));
        }
      } finally {
        for (const page of pages) await page.close().catch(e => trace.toolErrors.push(String(e)));
        if (api) await api.close().catch(e => trace.toolErrors.push(String(e)));
        write(id, trace);
        const row = evaluate(trace);
        console.log(id, row.status, row.reason);
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [, , mode, out, python] = process.argv;
  if (mode === "evaluate") {
    const traces = JSON.parse(readFileSync(0, "utf8"));
    console.log(JSON.stringify(Object.keys(plan).map(id => evaluate(traces[id] ??
      { id, shots: [], calls: [], failures: [], toolErrors: [], errors: [], issue: { kind: "not_run", reason: "缺少情境原件" } }))));
  } else if (mode === "collect") await collect(out, python);
  else throw new Error("expected collect or evaluate");
}
