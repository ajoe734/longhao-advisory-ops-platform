// S14.2. Capture only responses used by the mounted App, including its parallel timeline requests.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const operator = "service-agent", denied = "sales", adviser = "analyst-signer", supervisor = "service-supervisor", reviewer = "compliance-reviewer";
const base = "/api/v1/service-cases";
const digest = value => createHash("sha256").update(value).digest("hex");
const taipei = at => new Intl.DateTimeFormat("zh-TW", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Taipei" })
  .format(new Date(at)) + "（臺北）";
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
    return Object.fromEntries([operator, denied, "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      assert.equal(actor.actor_type, "human");
      assert.ok(actor.roles.includes(key.replace("-", "_")));
      if (key === denied) assert.deepEqual(actor.roles, ["sales"]);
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
  const path = join(output, `service-${state}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = digest(image);
}

const queue = base + "?limit=25&queue=support";
const version = row => "案件版本 v" + row.version;
const contract = row => row.linked_contract_id ?? "（未揭露或未連結）";
// What staff must read for each stored code in the seed. Written here, not imported from the page.
const WORDS = {
  new: "新受理", assigned: "已指派", web: "網站", email: "電子郵件", billing: "帳務", normal: "一般", internal: "內部筆記",
  drafted: "已起草，待覆核", approve: "核准", human_reviewed: "人工覆核", accepted: "通路已接受",
};
const words = code => WORDS[code] ?? assert.fail(`no wording for ${code}`);
// The seed asks M14 for one refund, for the member's own case. It waits for the finance checker, so
// only that case waits for it. The other case shares the customer and contract but has no refund.
const CASES = {
  "合成客服受理": { block: "notice_required", words: "合成客服來源摘要", refund: null },
  "帳單與服務期間": { block: "refund_outcome_pending", words: "請問年費的服務期間從哪一天開始計算？", refund: "approval_pending" },
};

export function assertService(row, work, history) {
  const expected = CASES[row.subject];
  for (const step of [work, history]) {
    const { detail, interactions, responses } = step.http;
    const { context, ...listed } = detail.body;
    assert.deepEqual(listed, row, "queue and detail disagree");
    assert.ok(!("context" in row));
    assert.equal(context.description, expected.words);
    assert.equal(context.refund?.state ?? null, expected.refund);
    assert.equal(context.contract?.id ?? null, row.linked_contract_id);
    // Neither case cites research or has a saved next step.
    assert.deepEqual([context.research, context.progress], [null, null]);
    assert.equal(detail.etag, `"${row.version}"`);
    assert.equal(detail.block, expected.block);
    assert.equal(step.version, version(row));
    assert.ok(step.entry.endsWith("#/support/" + row.id));
    for (const item of interactions.body.items) assert.equal(item.case_id, row.id);
    for (const item of responses.body.items) {
      if (item.record_type !== "approval") assert.equal(item[item.record_type].case_id, row.id);
    }
  }
  assert.deepEqual(work.http.detail.body, history.http.detail.body);
  for (const key of ["interactions", "responses"]) {
    assert.deepEqual(work.http[key].body.items, history.http[key].body.items);
  }
  assert.deepEqual(work.header, [
    row.subject, "行政客服與申訴・" + words(row.state),
    `承辦人 ${row.assignee_id ?? "未指派"}・首次回應期限 ${taipei(row.first_response_due_at)}`,
    ...(row.linked_contract_id ? ["關聯契約 " + row.linked_contract_id] : []),
  ]);
  assert.deepEqual(history.header, [row.subject, `${row.id} · ${words(row.state)} · 優先 ${words(row.priority)}`]);
  assert.deepEqual(history.refs, [
    "契約：" + contract(row), "研究引用：" + (row.linked_publication_id ?? "（未揭露或未連結）"),
    "退款：" + (row.linked_refund_id ?? "（尚未由 M14 確認）"),
  ]);
  const { interactions, responses } = history.http;
  const notes = interactions.body.items.flatMap(note => [
    [words(note.channel), words(note.direction), taipei(note.occurred_at)].join(" · "), "內部筆記：" + note.summary,
  ]);
  const events = responses.body.items.flatMap(item => {
    if (item.draft) return [taipei(item.occurred_at) + " · 回覆草稿", "狀態：" + words(item.draft.state)];
    if (item.approval) return [taipei(item.occurred_at) + " · 草稿核定",
      `${words(item.approval.decision)} · ${words(item.approval.approval_mode)}`];
    return [`${taipei(item.occurred_at)} · ${words(item.response.channel)}回覆`, "送達狀態：" + words(item.response.state)];
  });
  assert.deepEqual(history.notes, notes.length ? notes : ["尚無互動紀錄。"]);
  assert.deepEqual(history.responses, events.length ? events : ["尚無回覆流程紀錄。"]);
  assert.ok(history.close_disabled && history.reopen_disabled);
}

async function service(page, trace, check, actors) {
  const screen = page.locator(".screen");
  const identity = page.locator(".identity select");
  const back = () => screen.getByRole("link", { name: "返回佇列", exact: true }).click();
  const history = () => button(screen, "案件歷程").click();
  const observed = [];
  async function texts(root, selector) {
    const nodes = await root.locator(selector).all();
    assert.ok(nodes.length);
    return Promise.all(nodes.map(async node => {
      assert.ok(await node.isVisible());
      return node.innerText();
    }));
  }

  async function visit(phase, row, tab, action, key = operator) {
    check.stage = phase;
    const actor = actors[key];
    const id = row && base + "/" + row.id;
    const limit = tab === "work" ? 25 : 50;
    const paths = !row ? { queue } : {
      detail: id, interactions: id + "/interactions?limit=" + limit, responses: id + "/responses?limit=" + limit,
      ...(tab === "work" ? { fulfillments: id + "/fulfillments?limit=25" } : {}),
    };
    const http = {};
    const step = { phase, http };
    check.steps.push(step);
    const waits = Object.entries(paths).map(async ([name, path]) => {
      const res = await page.waitForResponse(async r => r.url() === origin + path && r.request().method() === "GET"
        && (await r.request().allHeaders()).authorization === actor.authorization);
      const headers = res.headers();
      http[name] = { actor: key, actor_id: actor.actor_id, method: res.request().method(), path,
        status: res.status(), etag: headers.etag ?? null, block: headers["x-service-closure-block"] ?? null,
        correlation: headers["x-correlation-id"], body: await res.json() };
      assert.equal(res.status(), key === operator ? 200 : 403);
    });
    await Promise.all([...waits, action()]);
    assert.equal(await identity.inputValue(), key);
    step.entry = page.url().slice(origin.length);
    assert.equal(step.entry, trace.entry + (row ? "/" + row.id : ""));
    return step;
  }

  async function select(phase, action) {
    const list = await visit("queue-" + phase, null, null, action);
    const items = list.http.queue.body.items;
    const found = items.filter(r => phase === "initial" ? r.subject === "合成客服受理"
      : r.subject === "帳單與服務期間" && r.assignee_id === actors[operator].actor_id);
    assert.equal(found.length, 1);
    const [row] = found;
    const rows = screen.locator(".m13-table tbody tr");
    const target = rows.nth(items.indexOf(row));
    const open = button(target, row.subject);
    await open.waitFor();
    assert.equal(await rows.count(), items.length);
    assert.equal(await button(screen, "行政客服與申訴").getAttribute("aria-pressed"), "true");
    list.cells = await texts(target, "td");
    assert.deepEqual(list.cells, [row.subject, words(row.intake_channel), "客戶 …" + row.customer_id.slice(-6),
      words(row.category), words(row.priority), taipei(row.resolution_due_at),
      row.assignee_id ? "承辦 …" + row.assignee_id.slice(-6) : "未指派", "待受理"]);
    if (phase === "initial") await screenshot(page, check, "queue", open);
    await open.focus();
    await examine(phase, row, () => open.press("Enter"));
    observed.push(row);
    return row;
  }

  async function examine(phase, row, action) {
    const work = await visit("work-" + phase, row, "work", action);
    const heading = page.getByRole("heading", { level: 2, name: row.subject, exact: true });
    await heading.waitFor();
    work.header = await texts(screen.locator("header").filter({ has: heading }), ":scope > h2, :scope > p");
    const label = screen.getByText(version(row), { exact: true });
    await label.waitFor();
    work.version = await label.innerText();
    assert.equal(await screen.locator("blockquote").innerText(), CASES[row.subject].words);
    const detail = await visit(phase, row, "history", history);
    const panel = screen.locator("main.m13-stack").filter({ has: page.locator("#timeline") });
    await panel.waitFor();
    assert.equal(await button(screen, "案件歷程").getAttribute("aria-pressed"), "true");
    detail.header = await texts(panel, "header > h1, header > h1 + p");
    detail.version = await panel.getByText(version(row), { exact: true }).innerText();
    detail.refs = await texts(panel, '[aria-labelledby="contract-refs"] p');
    const timeline = id => texts(panel.locator(`[aria-labelledby="${id}"]`), ":scope > p, li > span, li > p");
    detail.notes = await timeline("timeline");
    detail.responses = await timeline("response-timeline");
    detail.close_disabled = await button(panel, "結案").isDisabled();
    detail.reopen_disabled = await button(panel, "重開案件").isDisabled();
    assertService(row, work, detail);
    const text = await screen.textContent();
    for (const prior of observed.filter(item => item.id !== row.id)) {
      for (const value of [prior.id, prior.subject, prior.linked_contract_id, "核對合成契約期間"]) {
        if (value) assert.ok(!text.includes(value));
      }
    }
    await screenshot(page, check, phase, panel.locator(phase === "reload" ? "#response-timeline" : "header h1"));
  }

  await select("initial", () => page.goto(origin + trace.entry));
  const other = await select("switch", back);
  await examine("reload", other, () => page.reload());

  async function reject(phase, row, tab, action, message) {
    const step = await visit(phase, row, tab, action, denied);
    const target = screen.getByText(message, { exact: tab !== "work" });
    await target.waitFor();
    if (tab !== "work") await exact(screen, "無權限");
    step.message = tab === "work" ? await target.evaluate(el => el.firstChild.textContent.trim()) : await target.innerText();
    for (const res of Object.values(step.http)) assert.equal(res.body.code, "forbidden");
    assert.equal(await screen.locator(".m13-table, .m13-panel, [aria-label='結案與重開'], form").count(), 0);
    const text = await screen.textContent();
    for (const item of observed) {
      for (const value of [item.id, item.customer_id, item.subject, item.linked_contract_id, "核對合成契約期間"]) {
        if (value) assert.ok(!text.includes(value));
      }
    }
    step.cleared = true;
    if (phase === "denied") await screenshot(page, check, phase, target);
  }
  await reject("denied-work", other, "work", () => identity.selectOption(denied),
    "目前身分無權查看此案件，或案件不存在。");
  await reject("denied", other, "history", history, "此案件不存在或尚未完成身份驗證，無法顯示契約／付款細節。");
  await reject("denied-queue", null, null, back, "此佇列不在你的授權範圍。");
}

// S14.1 to S14.3 with real commands, at 1440 only. Each stage is a separate synthetic App behind its own
// *.localhost name (run.py ServiceFlow), so these writes never reach the read-only world above.
// `ui` is the browser here and an offline DOM in apps/admin/tests/service-flow-dom.mjs: both run this one script.
const AREA = '[aria-label="服務工作區"]', VIEW = '[aria-label="日程視圖"]', DUTY = '[aria-label="選中義務"]';
const DECIDE = '[aria-label="結案與重開"]', PLAN = '[aria-label="履約日程與待安排工作"]';
const PROGRESS = 'form[data-draft="save_case_progress"]', WORK = 'form[data-draft="record_service_fulfillment"]';

export async function serviceFlow(ui) {
  const schedule = async (stage, actor = operator) => {
    const ids = await ui.open(stage, actor, "/support");
    await ui.click(AREA, "履約日程");
    return ids;
  };
  const view = name => ui.click(VIEW, name);
  const select = () => ui.click(`${PLAN} .m13-table tbody button`);
  const open = (ids, key, actor = operator, title = `${PROGRESS}, ${DECIDE}`) =>
    ui.open("desk", actor, "/support/" + ids[key]).then(() => ui.see(title));

  // S14.1. What stops a booking comes first, on the same unbooked duty.
  await schedule("review-full");
  await select();
  await ui.see(DUTY, "尚無約定紀錄");
  await ui.shot("schedule-full", DUTY);
  await schedule("review-outage");
  await ui.see(PLAN, "到期義務清單未完整載入");
  await ui.shot("schedule-outage", PLAN);
  await schedule("review-due", denied);
  await ui.see(".screen", "目前無權查看履約日程");
  await ui.shot("schedule-denied", ".screen");
  const desk = await schedule("desk");
  await ui.see(PLAN, "目前沒有待安排的到期義務");
  await ui.shot("schedule-empty", PLAN);

  const review = await schedule("review-due");
  await select();
  await ui.see(DUTY, "尚無約定紀錄");
  await ui.shot("schedule-due", DUTY);
  await ui.fill(DUTY + " select", review.slots[0]);
  await ui.fault("lost", "/annual-review");
  await ui.click(DUTY, "安排服務");
  await ui.see(DUTY, "只能沿用原請求確認結果");
  await ui.shot("schedule-unknown", DUTY);
  await ui.click(DUTY, "沿用原請求確認結果");
  await ui.see(PLAN, "目前沒有待安排的到期義務");
  await view("到期");
  await select();
  await ui.see(DUTY, "・時段 ");
  await ui.shot("schedule-booked", DUTY);

  const invited = await schedule("invited");
  await view("到期");
  await select();
  await ui.fill(DUTY + " form:nth-of-type(2) input", invited.notice);
  await ui.click(DUTY, "記錄客戶未回覆");
  await ui.see(PLAN, "客戶未回覆");
  await view("待客戶");
  await select();
  await ui.see(DUTY, "已送達，客戶未回覆");
  await ui.shot("schedule-unanswered", DUTY);
  await ui.fill(DUTY + " select", invited.slots[1]);
  await ui.fill(DUTY + " form:nth-of-type(1) input", "客戶改約次日");
  await ui.click(DUTY, "調整約定時間");
  await ui.see(PLAN, "目前沒有符合條件的工作");
  await view("到期");
  await select();
  await ui.see(DUTY, "原因：客戶改約次日");
  await ui.shot("schedule-moved", DUTY);

  // S14.2. A request that never arrived is sent again unchanged, only after the case was read again.
  await open(desk, "question", adviser);
  await ui.fill(PROGRESS + ' [name="note"]', "已核對客戶收到的正式研究版本");
  await ui.fill(PROGRESS + ' [name="next"]', "回覆風險假設");
  await ui.fault("dropped", "/progress");
  await ui.click(PROGRESS, "儲存處理");
  await ui.see(".screen", "結果尚未確認");
  await ui.shot("case-unknown", ".screen aside");
  await ui.click(".screen", "重讀原案件");
  await ui.click(".screen", "重送原請求");
  await ui.see(".screen", "作業已記錄。");
  await ui.shot("case-progress", '[aria-label="原始問題"]');

  await ui.fault("dropped", "/interactions?limit=25");
  await open(desk, "handed", operator, '[role="alert"]');
  await ui.shot("case-load-failed", '.screen [role="alert"]');
  await ui.click(".screen", "重新整理");
  await ui.click("details.panel > summary");
  await ui.see(".screen", "轉交至資訊");
  await ui.shot("case-waiting", "details.panel");
  await ui.fill(PROGRESS + ' [name="note"]', "較早開啟的分頁");
  await ui.fill(PROGRESS + ' [name="next"]', "不應覆寫");
  await ui.elsewhere(operator, "/service-cases/" + desk.handed, "/progress",
    { note: "資訊回覆仍在查修", next_step: "等待修復證據" });
  await ui.click(PROGRESS, "儲存處理");
  await ui.see(".screen", "案件已更新，請核對新版本後再送出。");
  await ui.shot("case-conflict", '.screen [role="alert"]');
  await open(desk, "withdrawn");
  await ui.shot("case-withdrawn", '[data-state="research-unusable"]');
  await open(desk, "restricted");
  await ui.click("details.panel > summary");
  await ui.shot("case-restricted", "details.panel");

  // S14.3.
  await open(desk, "refund", reviewer, DECIDE);
  await ui.shot("close-refund", DECIDE);
  await open(desk, "done");
  await ui.fill(WORK + ' [name="source"]', "synthetic-call-1");
  await ui.fill(WORK + ' [name="minutes"]', "15");
  await ui.see(WORK, "與來源不同的理由");
  await ui.shot("close-time", WORK);
  await ui.fill(WORK + ' [name="correction"]', "扣除等待轉接三分鐘");
  await ui.fill(WORK + ' [name="summary"]', "已說明帳單期間");
  await ui.click(WORK, "記錄實際履約");
  await ui.see(".screen", "校正理由：扣除等待轉接三分鐘");
  // The performer finds a mistake afterwards. The entry already stored is replaced, never edited.
  const correction = 'form[data-draft^="correct:"]';
  await ui.click(".ux-service-fieldset section ol details > summary");
  await ui.fill(correction + ' [name="minutes"]', "14");
  await ui.fill(correction + ' [name="reason"]', "再扣除誤計一分鐘");
  await ui.click(correction, "送出校正，保留原值");
  await ui.see(".screen", "校正理由：再扣除誤計一分鐘");
  await ui.shot("time-corrected", ".ux-service-fieldset section ol details");
  await ui.shot("close-ready", DECIDE);
  const close = async code => {
    await ui.fill(DECIDE + ' [aria-label="結案類型"]', code);
    await ui.fill(DECIDE + ' [aria-label="對客處置摘要"]', "已說明原問題與限制");
    await ui.click(DECIDE, "結案");
  };
  await ui.fault("lost", "/resolution");
  await close("service_provided");
  await ui.see(DECIDE, "結果未知");
  await ui.click(DECIDE, "查詢原案並比較");
  await ui.see(DECIDE, "核對差異，重讀並重新填寫");
  await ui.shot("close-unknown", DECIDE);
  await ui.click(DECIDE, "核對差異，重讀並重新填寫");
  await ui.see(DECIDE, "本案已結案。");
  await ui.shot("closed", DECIDE);
  await ui.fill(DECIDE + ' [aria-label="重開類別"]', "same_problem_recurred");
  await ui.fill(DECIDE + ' [aria-label="原處置不足的具體原因"]', "帳單期間再次顯示錯誤");
  await ui.click(DECIDE, "重開案件");
  await ui.see(".screen", "已重開");
  await ui.shot("reopened", "details.panel");
  await open(desk, "silent");
  await close("customer_no_response");
  await ui.see(DECIDE, "本案已結案。");
  await ui.shot("close-silent", DECIDE);
  await open(desk, "served", supervisor, '[aria-label="原案成本"]');
  await ui.click('[aria-label="原案成本"]', "查看成本明細");
  await ui.see('[aria-label="原案成本"]', "暫估成本");
  await ui.shot("cost-estimated", '[aria-label="原案成本"]');

  // UC-14-E.
  await ui.open("desk", operator, "/support");
  await ui.click(AREA, "會員活動");
  const activities = '[aria-label="會員活動履約"]';
  await ui.click(activities, "合成會員投資展望說明會");
  const roll = '[aria-label="選中活動"]';
  await ui.fill(roll + ' [name="attendance"]', "attended");
  await ui.fill(roll + " fieldset label:nth-of-type(3) select", "declined");
  await ui.fill(roll + ' [name="evidence"]', desk.signed_in);
  await ui.fill(roll + ' [name="reason"]', "依現場簽到");
  await ui.click(roll, "登錄本次紀錄");
  await ui.see(roll, "僅保存履約成果，不派銷售案");
  await ui.see(roll, "依現場簽到");
  await ui.shot("activity", roll);
  await ui.click(activities, "合成會員交流會");
  await ui.fill(roll + ' [name="attendance"]', "attended");
  await ui.fill(roll + " fieldset label:nth-of-type(3) select", "granted");
  await ui.fill(roll + ' [name="consent"]', desk.consent);
  await ui.fill(roll + ' [name="evidence"]', desk.signed_in);
  await ui.fill(roll + ' [name="reason"]', "已核對簽到及聯絡意願");
  await ui.click(roll, "登錄本次紀錄");
  await ui.click(roll, "受理活動後聯絡");
  const intake = roll + " details[open] form";
  await ui.fill(intake + ' [name="subject"]', "交流會後續需求");
  await ui.fill(intake + ' [name="description"]', "會員要求聯絡說明服務內容");
  await ui.shot("activity-intake", intake);
  await ui.click(intake, "建立案件");
  await ui.see(".screen", "交流會後續需求");
  await ui.shot("activity-created", '[aria-label="原始問題"]');
}

/** Runs inside the page. What a person can read and press, and whether the layout fits the window without covering a field. */
export function observe() {
  const root = document.querySelector(".screen");
  const named = off => [...root.querySelectorAll("button")].filter(b => b.matches(":disabled") === off).map(b => b.textContent.trim());
  // A field must not reach into its neighbour. A long option once hid the actual time beside it.
  const covered = [...root.querySelectorAll(".ux-service-form")].flatMap(form => {
    const cells = [...form.children].filter(cell => cell.getClientRects().length);
    return [...form.querySelectorAll("input, select, textarea, button")].filter(field => {
      const a = field.getBoundingClientRect();
      return a.width && cells.some(cell => {
        const b = cell.getBoundingClientRect();
        return !cell.contains(field) && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
      });
    }).map(field => field.name || field.textContent.trim());
  });
  return { text: (root.innerText ?? root.textContent).replace(/\s+/g, ""), enabled: named(false), disabled: named(true),
    entry: location.pathname + location.search + location.hash, actor: document.querySelector(".identity select").value,
    covered, overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth };
}

/** Runs inside the page: the same person saves from another tab, on the version that is current there. */
export async function saveElsewhere([key, path, suffix, body]) {
  const people = await fetch("/internal/platform/dev-identities").then(r => r.json());
  const { authorization: Authorization } = people.items.find(row => row.key === key);
  const current = await fetch("/api/v1" + path, { headers: { Authorization } });
  const saved = await fetch("/api/v1" + path + suffix, { method: "POST", body: JSON.stringify(body), headers: { Authorization,
    "Content-Type": "application/json", "If-Match": current.headers.get("ETag"), "Idempotency-Key": "elsewhere-" + Date.now() } });
  return saved.status;
}

async function captureFlow(browser) {
  const port = new URL(origin).port;
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-TW",
    timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
  const trace = { width: 1440, height: 900, started: new Date().toISOString(), shots: [], faults: [], confirms: 0, external_requests: 0 };
  let armed = null, unhealthy = false;
  await context.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.port !== port || !url.hostname.endsWith(".localhost")) {
      trace.external_requests++;
      return route.abort();
    }
    if (!armed || !(url.pathname + url.search).endsWith(armed.suffix)) return route.continue();
    const fault = armed;
    armed = null;
    if (fault.fate === "lost") await route.fetch({ maxRedirects: 0 });
    trace.faults.push([fault.fate, route.request().method(), fault.suffix]);
    return route.abort("connectionreset");
  });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on("pageerror", () => { unhealthy = true; });
  page.on("dialog", dialog => { trace.confirms++; return dialog.accept(); });
  const at = scope => page.locator(scope).filter({ visible: true }).first();
  const ui = {
    async open(stage, actor, path) {
      trace.stage = stage + path.replace(/\/[0-9a-f-]{36}$/, "/:id");
      // A new document each time. A changed hash alone would keep the previous stage's session.
      await page.goto("about:blank");
      await page.goto(`http://${stage}.localhost:${port}/admin/?as=${actor}#${path}`);
      await page.locator(".screen").waitFor();
      return page.evaluate(() => fetch("/internal/service-flow").then(r => r.json()));
    },
    click: (scope, name) => (name ? button(at(scope), name) : at(scope)).click(),
    async fill(selector, value) {
      const field = at(selector);
      await field.waitFor();
      if (await field.evaluate(el => el.tagName) === "SELECT") await field.selectOption(value);
      else await field.fill(value);
    },
    see: (scope, text) => (text ? page.locator(scope).filter({ hasText: text }) : page.locator(scope)).first().waitFor(),
    fault: async (fate, suffix) => { armed = { fate, suffix }; },
    async elsewhere(...args) { assert.equal(await page.evaluate(saveElsewhere, args), 200); },
    async shot(name, target) {
      trace.stage = name;
      await page.evaluate(() => document.fonts.ready.then(() => undefined));
      const node = page.locator(target).first();
      await node.waitFor();
      await node.evaluate(el => el.scrollIntoView({ block: "center" }));
      const image = await page.screenshot({ path: join(output, `service-${name}-1440.png`), timeout: 5000, mask: [page.locator(".identity")] });
      trace.shots.push({ name, ...await page.evaluate(observe), image: digest(image) });
    },
  };
  try {
    await withinDeadline(serviceFlow(ui), 150000);
    assert.ok(!armed && !unhealthy);
    trace.finished = new Date().toISOString();
    delete trace.stage;
    trace.result = "PASS";
  } catch (error) {
    trace.result = "FAIL";
    trace.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
    await page.screenshot({ path: join(output, "service-flow-failure-1440.png"), timeout: 5000, mask: [page.locator(".identity")] }).catch(() => {});
    console.error("S14 flow", trace.stage, trace.failure);
  } finally {
    await context.close();
  }
  return trace;
}

// Playwright's locator timeout does not cover response bodies. Bound each
// viewport independently so a stalled exchange still leaves a failure trace.
async function withinDeadline(operation, limit = 60000) {
  let timer;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new DOMException("viewport deadline", "TimeoutError")), limit);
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
        await withinDeadline(service(page, trace, check, actors));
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
        console.error("S14.2", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "service.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
    trace.flow = await captureFlow(browser);
    if (trace.flow.result !== "PASS") process.exitCode = 1;
    trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
    writeFileSync(join(output, "service.json"), JSON.stringify(trace, null, 2));
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S14.2 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
