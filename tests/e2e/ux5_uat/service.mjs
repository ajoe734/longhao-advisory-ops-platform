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
const operator = "service-agent", denied = "sales";
const base = "/api/v1/service-cases";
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
    row.subject, "行政客服與申訴・" + ({ new: "新受理", assigned: "已指派" })[row.state],
    `承辦人 ${row.assignee_id ?? "未指派"}・首次回應期限 ${row.first_response_due_at}`,
    ...(row.linked_contract_id ? ["關聯契約 " + row.linked_contract_id] : []),
  ]);
  assert.deepEqual(history.header, [row.subject, [row.id, row.state, row.priority].join(" · ")]);
  assert.deepEqual(history.refs, [
    "契約：" + contract(row), "研究引用：" + (row.linked_publication_id ?? "（未揭露或未連結）"),
    "退款：" + (row.linked_refund_id ?? "（尚未由 M14 確認）"),
  ]);
  const { interactions, responses } = history.http;
  const notes = interactions.body.items.flatMap(note => [
    [note.channel, note.direction, note.occurred_at].join(" · "), "內部筆記：" + note.summary,
  ]);
  const events = responses.body.items.flatMap(item => {
    if (item.draft) return [item.occurred_at + " · 回覆草稿", "狀態：" + item.draft.state];
    if (item.approval) return [item.occurred_at + " · 草稿核定",
      `${item.approval.decision} · ${item.approval.approval_mode}`];
    return [`${item.occurred_at} · ${item.response.channel} 回覆`, "送達狀態：" + item.response.state];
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
    assert.deepEqual(list.cells, [row.subject, row.intake_channel, "客戶 …" + row.customer_id.slice(-6),
      row.category, row.priority, row.resolution_due_at,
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
    "actor cannot read this service workspace");
  await reject("denied", other, "history", history, "此案件不存在或尚未完成身份驗證，無法顯示契約／付款細節。");
  await reject("denied-queue", null, null, back, "此佇列不在你的授權範圍。");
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
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S14.2 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
