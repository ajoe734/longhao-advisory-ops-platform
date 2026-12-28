import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { once } from "node:events";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { inflateSync, crc32 } from "node:zlib";

const maker = "finance-operator",
  checker = "finance-checker";
const base = "/api/v1/finance/";
const routes = ["reconciliation", "close", "expenditure"];
const empty = ["此狀態沒有差異", "尚無任何期間", "尚無預算"];
const common = [
  "初次載入",
  "真正空清單",
  "載入失敗",
  "必填／跨欄錯誤",
  "權限不足",
  "他人已修改",
  "外部處理中",
  "結果未知",
  "退回補正",
  "恢復完成",
  "不採用／撤回／終止",
];
const specific = [
  ["待處理", "無差異／載入失敗", "結果未知", "版本衝突"],
  ["可覆核", "政策待核定", "關帳後更正", "外部入帳未知"],
  ["待補憑證", "超預算／帳戶變更", "出款未知", "已付款／重複憑證"],
];
// Each cell references actual observations. A missing fixture cannot satisfy a state.
const mapping = [
  [
    "conflict",
    "pending",
    "lost",
    "resolved",
    "resolved",
    null,
    "pending",
    "empty error",
    "lost resolved",
    "conflict",
  ],
  [
    null,
    "export",
    "export",
    "returned",
    "ack",
    "terminated",
    "review posted",
    "policy",
    "locked adjust restated",
    "export query ack",
  ],
  [
    null,
    "rail",
    "batch-lost",
    "returned",
    "paid",
    null,
    "draft",
    null,
    "rail inquiry paid",
    "duplicate original paid",
  ],
];
const missing = {
  "1-他人已修改": "CloseWorkspace 缺可比較他人關帳版次並重新套用的入口",
  "2-他人已修改": "付款批次缺競爭後比較與重套入口",
  "2-超預算／帳戶變更": "超預算見 budget、blocked。spending_inbox 固定帳戶，bridge 未提供更換收款帳戶命令",
};
export function states(rows) {
  return routes.flatMap((route, i) =>
    [...common, ...specific[i]].map((state, j) => {
      const refs = ["loading", "empty", "error", "required", "denied", ...mapping[i]][j];
      const shots = refs?.split(" ").map((x) => i + 1 + "-" + x) ?? [];
      const reason = missing[i + "-" + state] ?? route + " 未提供此筆撤回／終止操作或對應 bridge 事件";
      const status = !refs
        ? "not_run"
        : shots.every((id) => rows.some((r) => r.id === id && r.status === "passed"))
          ? "passed"
          : "failed";
      return {
        screen: "S15." + (i + 1),
        kind: j < common.length ? "common" : "specific",
        state,
        shots,
        status,
        ...(!refs ? { reason } : {}),
      };
    }),
  );
}
const sha = (data) => createHash("sha256").update(data).digest("hex");
export function png(bytes) {
  assert.equal(bytes.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  let pos = 8,
    end = false;
  const parts = [];
  while (pos < bytes.length) {
    assert(!end);
    const size = bytes.readUInt32BE(pos),
      type = bytes.toString("ascii", pos + 4, pos + 8);
    const data = bytes.subarray(pos + 8, pos + 8 + size);
    assert.equal(crc32(bytes.subarray(pos + 4, pos + 8 + size)), bytes.readUInt32BE(pos + 8 + size));
    if (pos === 8) {
      assert.equal(type, "IHDR");
      assert.deepEqual([data.readUInt32BE(), data.readUInt32BE(4), data[8]], [1440, 900, 8]);
      assert([2, 6].includes(data[9]));
    }
    if (type === "IDAT") parts.push(data);
    end = type === "IEND";
    pos += 12 + size;
  }
  assert(end);
  const raw = inflateSync(Buffer.concat(parts), { maxOutputLength: 5200000 });
  assert.equal(raw.length, 900 * (1 + 1440 * (bytes[25] === 2 ? 3 : 4)));
  assert(new Set(raw.subarray(0, 500000)).size > 8);
}

export function replay(calls, suffix, effects) {
  const attempts = calls.filter((c) => c.method === "POST" && c.path.startsWith(base));
  assert.equal(attempts.length, 2);
  const [a, b] = attempts;
  assert(a.path.endsWith(suffix) && a.key && a.body && a.version && a.lost && !b.lost);
  assert(a.status >= 200 && a.status < 300);
  assert.deepEqual({ ...a, lost: false }, b);
  assert.equal(effects, 1);
}

export const checks = {
  "1-pending": /短收或溢收.*-50 TWD.*待銀行結算.*須由匯入人以外/,
  "1-required": /差異理由代碼/,
  "1-conflict": /他人已修改.*competing_review/,
  "1-lost": /結果未知.*不可重送/,
  "1-resolved": /查明中/,
  "2-required": /認列政策版本/,
  "2-policy": /操作失敗/,
  "2-review": /分錄預覽.*483 TWD/,
  "2-terminated": /終止生效 2026-01-16/,
  "2-posted": /控制總額 借方 483 TWD.*貸方 483 TWD/,
  "2-returned": /已退回|認列批次遭退回/,
  "2-locked": /原期間已鎖定/,
  "2-adjust": /原期間已鎖定.*分錄預覽/,
  "2-restated": /已重編.*調整 1000 TWD，入帳 2026-02-03/,
  "2-export": /外部接收結果未知/,
  "2-query": /相同分錄不會重新匯出/,
  "2-ack": /待覆核關帳版本/,
  "3-budget": /超出核定預算。獨立核准調整前/,
  "3-blocked": /超出核定預算.*PAYMENT_OVER_BUDGET/,
  "3-duplicate": /操作失敗.*PAYABLE_DUPLICATE_VOUCHER/,
  "3-original": /已付款原批次/,
  "3-required": /具體用途/,
  "3-draft": /待補憑證或驗收.*待歸集/,
  "3-batch-lost": /結果未知.*不可重送/,
  "3-batch-back": /建立付款批次/,
  "3-maker": /等待非製單人/,
  "3-returned": /已退回/,
  "3-rail": /出款結果未知.*不可再次付款/,
  "3-inquiry": /出款未知/,
  "3-paid": /已付款（送出 1 次）.*銀行 bank-77/,
  "3-cost": /待歸集，缺依據.*未分攤 12000/,
  "3-approved": /12000.00 TWD · 已核准.*歷次方法 1/,
};
for (let n = 1; n <= 3; n++) {
  checks[n + "-loading"] = /載入中/;
  checks[n + "-error"] = /操作失敗/;
  checks[n + "-empty"] = new RegExp(empty[n - 1]);
  checks[n + "-denied"] = n === 3 ? /支出與應付僅限財會角色/ : /操作失敗/;
}

export function behavior(row) {
  const { id, text, calls, effects, actor } = row;
  assert.match(text, checks[id]);
  const posts = calls.filter((c) => c.method === "POST" && c.path.startsWith(base));
  if (id.endsWith("-denied")) {
    assert.equal(actor, "sales");
    assert.equal(calls.length, id === "3-denied" ? 0 : id === "1-denied" ? 1 : 3);
    assert(calls.every((c) => c.method === "GET" && c.status === 403));
  } else if (!id.endsWith("-loading")) {
    assert(calls.length && calls.every((c) => Number.isInteger(c.status) && c.status >= 200 && c.status < 500));
  }
  if (id.endsWith("-loading")) assert.equal(calls.length, 0);
  if (id.endsWith("-empty") || id.endsWith("-error") || id.endsWith("-required")) {
    assert(calls.every((c) => c.method === "GET" && c.status === 200));
  }
  if (id.endsWith("-empty")) {
    const list = ["reconciliation-items", "period-closes", "budgets"][Number(id[0]) - 1];
    const attempts = calls.filter((c) => c.path.startsWith(base + list + "?"));
    assert.deepEqual(
      attempts.map((c) => c.lost),
      [true, false],
    );
    assert.equal(attempts[0].path, attempts[1].path);
  }
  if (id === "1-pending" || id === "3-maker") assert.equal(actor, maker);
  if (id === "1-resolved" || id === "3-paid" || id === "2-posted") assert.equal(actor, checker);
  if (id === "1-lost" || id === "3-batch-lost") {
    assert.equal(posts.length, 1);
    assert(posts[0].lost && posts[0].key && posts[0].status < 300);
    assert.equal(effects, 1);
  }
  if (id.endsWith("-required")) assert.equal(posts.length, 0);
  if (id.endsWith("-error")) assert(calls.some((c) => c.lost) && !text.includes(empty[Number(id[0]) - 1]));
  if (id.endsWith("-empty")) assert(calls.some((c) => !c.lost && c.status === 200));
  if (id === "1-conflict") assert(posts.some((c) => c.status === 412));
  if (id === "1-resolved") replay(calls, "/resolution", effects);
  if (id === "3-batch-back") replay(calls, "/payment-batches", effects);
  if (id === "2-policy") assert(posts.length === 1 && posts[0].status >= 400 && effects === 0);
  if (id === "2-export" || id === "2-query" || id === "2-ack") {
    assert.equal(posts.length, 1);
    assert(posts[0].status < 300 && posts[0].key);
    assert.equal(effects, 1);
  }
  if (id === "2-ack") {
    const reads = calls.filter((c) => c.method === "GET" && c.path.startsWith(base + "accounting-exports/"));
    assert.equal(reads.length, 3);
    assert(reads.every((c) => c.path === reads[0].path && c.status === 200));
    assert.equal(posts[0].path, base + "accounting-exports");
    assert(!/外部接收結果未知|待外部回執/.test(text));
  }
  if (id === "3-returned") assert.equal(effects, 0);
  if (id === "3-original") assert.equal(effects, 1);
  if (id === "3-duplicate" || id === "3-blocked") {
    assert.equal(posts.at(-1).status, 409);
    assert.equal(effects, id === "3-duplicate" ? 1 : 0);
  }
  if (id === "3-paid") {
    assert.equal(posts.length, 4);
    assert(posts.every((c) => c.status < 300 && c.key));
    assert.equal(new Set(posts.slice(1).map((c) => c.path.split("/").at(-2))).size, 1);
    assert.equal(posts.filter((c) => c.path.endsWith("/approval")).length, 1);
    assert.equal(posts.filter((c) => c.path.endsWith("/inquiry")).length, 2);
    assert.equal(effects, 1);
  }
}

export function original(out, row) {
  const bytes = readFileSync(join(out, row.id + ".png"));
  assert.equal(sha(bytes), row.sha256);
  png(bytes);
}

export function inventory(rows) {
  assert.deepEqual(rows.map((r) => r.id).sort(), Object.keys(checks).sort());
}

export function verify(out, data, expected) {
  assert.deepEqual(data.context, expected);
  assert.deepEqual(data.failures, []);
  assert(data.edge && data.ua.includes("Edg/" + data.edge.split(".")[0] + "."));
  assert.match(data.ua, /Windows NT.*Edg\/\d+/);
  assert.equal(data.lang, "zh-TW");
  inventory(data.rows);
  for (const [before, after] of [
    ["1-lost", "1-resolved"],
    ["3-batch-lost", "3-batch-back"],
    ["2-export", "2-ack"],
    ["3-rail", "3-paid"],
  ]) {
    const earlier = data.rows.find((r) => r.id === before).calls;
    const later = data.rows.find((r) => r.id === after).calls;
    assert.deepEqual(later.slice(0, earlier.length), earlier);
  }
  for (const row of data.rows) {
    assert.equal(row.status, "passed", row.id);
    behavior(row);
    original(out, row);
  }
  assert.deepEqual(data.states, states(data.rows));
  assert.deepEqual(data.summary, summary(data.rows, data.states));
  assert(
    data.states.every((s) => s.status === "passed"),
    "required design states missing",
  );
}

function summary(rows, design) {
  const count = (items) =>
    Object.fromEntries(
      ["passed", "failed", "not_run"].map((status) => [
        status,
        items.filter((r) => r.status === status).length,
      ]),
    );
  return { observations: count(rows), design: count(design) };
}

async function bundle() {
  const root = resolve("apps/admin"),
    require = createRequire(join(root, "package.json"));
  const entry = "ledger-entry.js";
  const [result] = await require("vite").build({
    root,
    configFile: false,
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [
      {
        name: "ledger-mount",
        resolveId(id) {
          if (id.endsWith(entry)) return join(root, "ledger-entry.js").replaceAll("\\", "/");
        },
        load(id) {
          if (id.endsWith("/ledger-entry.js"))
            return `
          import {createRoot} from "react-dom/client";
          import {createElement} from "react";
          import "./src/styles.css";
          import {FinanceReconciliationScreen,FinanceCloseScreen,FinanceExpenditureScreen} from "./src/screens/finance.tsx";
          window.mount = ({index,identity,path,search})=>{
            const screen=[FinanceReconciliationScreen,FinanceCloseScreen,FinanceExpenditureScreen][index];
            createRoot(document.querySelector("main")).render(createElement(screen,{
              fetcher:window.fetch.bind(window),identity,path,template:path,search
            }));
          };`;
        },
      },
    ],
    build: { write: false, lib: { entry, formats: ["iife"], name: "ledger" } },
  });
  return {
    require,
    script: result.output.find((x) => x.type === "chunk").code,
    css: result.output.find((x) => x.fileName.endsWith(".css")).source,
  };
}

function bridge() {
  const child = spawn("python", ["-B", "-u", "apps/admin/tests/ledger_bridge.py"], {
    stdio: ["pipe", "pipe", "inherit"],
  });
  const closed = once(child, "close");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let pending = Promise.resolve();
  function rpc(message) {
    return (pending = pending.then(async () => {
      child.stdin.write(JSON.stringify(message) + "\n");
      const line = await lines.next();
      assert(!line.done, "ledger_bridge exited");
      return JSON.parse(line.value);
    }));
  }
  return {
    rpc,
    async close() {
      child.stdin.end();
      assert.equal((await closed)[0], 0);
    },
  };
}

async function capture(out, context) {
  assert.equal(process.platform, "win32");
  const { require, script, css } = await bundle();
  const { chromium } = require("playwright");
  const browser = await chromium.launch({ channel: "msedge", headless: false });
  const bridgeHost = bridge(),
    { rpc } = bridgeHost;
  const data = { context, rows: [], failures: [], edge: browser.version() };
  const save = () => {
    data.states = states(data.rows);
    data.summary = summary(data.rows, data.states);
    writeFileSync(join(out, "results.json"), JSON.stringify(data, null, 2));
  };
  async function scenario(n, name, run) {
    const page = await browser.newPage({
      locale: "zh-TW",
      viewport: { width: 1440, height: 900 },
      deviceScaleFactor: 1,
    });
    page.setDefaultTimeout(7000);
    const calls = [],
      errors = [];
    let actor, drop, hold, release, people, search;
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("dialog", (d) => d.accept());
    const button = (label, scope = page) => scope.getByRole("button", { name: label, exact: true });
    const field = (key, scope = page) => scope.locator('[name="' + key + '"]');
    const wait = async () => {
      await page.evaluate(
        () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))),
      );
      await page.waitForLoadState("networkidle");
      assert.deepEqual(errors, []);
    };
    const click = async (label, scope) => {
      await button(label, scope).click();
      await wait();
    };
    const fill = async (values, scope) => {
      for (const [key, value] of Object.entries(values)) {
        const el = field(key, scope);
        if ((await el.evaluate((e) => e.tagName)) === "SELECT") await el.selectOption(value);
        else await el.fill(value);
      }
    };
    const open = async (who, query = "", pause = false) => {
      actor = who;
      search = query;
      await page.goto("about:blank");
      const path = "/finance/" + routes[n - 1];
      if (pause)
        hold = new Promise((done) => {
          release = done;
        });
      await page.goto("https://synthetic.invalid/admin/#" + path + "?" + query);
      await page.addStyleTag({ content: css });
      await page.addScriptTag({ content: script });
      const { authorization, ...identity } = people[who];
      await page.evaluate((args) => window.mount(args), { index: n - 1, identity, path, search });
      if (pause) await page.getByText("載入中…", { exact: true }).first().waitFor();
      else await wait();
    };
    const shot = async (label, effects, focus) => {
      const id = n + "-" + label;
      if (focus) await page.getByText(focus, { exact: false }).first().scrollIntoViewIfNeeded();
      assert.equal(await page.locator("html").getAttribute("lang"), "zh-TW");
      const text = (await page.locator("main").textContent()).replaceAll("\n", " ");
      const bytes = await page.screenshot({ path: join(out, id + ".png"), fullPage: false });
      const row = {
        id,
        actor,
        search,
        text,
        effects,
        calls: structuredClone(calls),
        sha256: sha(bytes),
        status: "failed",
      };
      data.rows.push(row);
      behavior(row);
      row.status = "passed";
      save();
    };
    const api = async (path, body, version, who = checker) => {
      const headers = { Authorization: people[who].authorization, "Content-Type": "application/json" };
      if (body)
        Object.assign(headers, { "Idempotency-Key": "setup-" + randomUUID(), "If-Match": '"' + version + '"' });
      const r = await rpc({
        method: body ? "POST" : "GET",
        path: base + path,
        headers,
        body: JSON.stringify(body),
      });
      assert(r.status >= 200 && r.status < 300, path + " " + r.status);
      return body ? r.body : r.body.items;
    };
    try {
      const world = await rpc({ start: true });
      const identities = await rpc({ method: "GET", path: "/internal/platform/dev-identities", headers: {} });
      people = Object.fromEntries(identities.body.items.map((p) => [p.key, p]));
      await page.route("**/*", async (route) => {
        try {
          const req = route.request(),
            url = new URL(req.url());
          assert.equal(url.origin, "https://synthetic.invalid");
          if (url.pathname === "/admin/")
            return await route.fulfill({
              contentType: "text/html",
              body: '<!doctype html><html lang="zh-TW"><meta charset="utf-8"><main></main></html>',
            });
          if (url.pathname === "/favicon.ico") return await route.abort();
          assert(
            url.pathname.startsWith(base) || url.pathname === "/internal/platform/world/assets",
            url.pathname,
          );
          if (hold) await hold;
          const method = req.method(),
            path = url.pathname + url.search,
            headers = req.headers(),
            body = req.postData() ?? undefined;
          const answer = await rpc({
            method,
            path,
            body,
            headers: { ...headers, Authorization: people[actor].authorization },
          });
          const lost = !!drop?.(method, path);
          if (lost) drop = null;
          calls.push({
            actor,
            method,
            path,
            key: headers["idempotency-key"],
            version: headers["if-match"],
            body,
            status: answer.status,
            lost,
          });
          if (lost) return await route.abort("failed");
          await route.fulfill({
            status: answer.status,
            json: answer.body,
            headers: answer.headers.etag ? { etag: answer.headers.etag } : {},
          });
        } catch (e) {
          errors.push(String(e));
          await route.abort().catch(() => {});
        }
      });
      data.ua = await page.evaluate(() => navigator.userAgent);
      data.lang = await page.evaluate(() => navigator.language);
      await run({
        world,
        page,
        api,
        button,
        click,
        field,
        fill,
        open,
        shot,
        wait,
        calls,
        drop: (fn) => {
          drop = fn;
        },
        resume: async () => {
          release();
          hold = null;
          await wait();
        },
      });
      assert.deepEqual(errors, []);
    } catch (e) {
      console.error(name, e);
      data.failures.push({ name, error: String(e), calls, errors });
      await page.screenshot({ path: join(out, "failed-" + name + ".png") }).catch(() => {});
    } finally {
      release?.();
      await page.close();
      save();
    }
  }
  try {
    await scenarios(scenario, rpc);
    for (const id of Object.keys(checks)) {
      if (!data.rows.some((r) => r.id === id))
        data.rows.push({ id, status: "not_run", reason: "see scenario failures" });
    }
    save();
  } finally {
    await browser.close();
    await bridgeHost.close();
  }
}

async function scenarios(scenario, rpc) {
  const period = "period=2026-01-01:2026-02-01";
  const dates = { start: "2026-01-01", end: "2026-02-01", policy: "service_period_straight_line_v1" };
  const proof = "登錄合成附件";
  const form = (button, label) => button(label).locator("xpath=ancestor::form");
  for (const n of [1, 2, 3]) {
    await scenario(n, "list-" + n, async (u) => {
      const list = ["reconciliation-items", "period-closes", "budgets"][n - 1];
      u.drop((m, path) => path.startsWith(base + list + "?"));
      await u.open(maker, n === 3 ? "tab=budgets" : "", true);
      await u.shot("loading");
      await u.resume();
      await u.shot("error");
      await u.click(
        "重新整理",
        u.page
          .locator("section")
          .filter({ has: u.page.locator('[role="alert"]') })
          .last(),
      );
      await u.shot("empty");
    });
    await scenario(n, "denied-" + n, async (u) => {
      await u.open("sales");
      await u.shot("denied", 0);
    });
  }
  for (const conflict of [false, true])
    await scenario(1, conflict ? "competition" : "resolution", async (u) => {
      await rpc({ receipt: conflict ? "1100" : "1000" });
      const [row] = await u.api("reconciliation-items"),
        query = "item=" + row.id;
      const submit = "提交處理決定";
      if (!conflict) {
        await u.open(maker, query);
        assert.equal(await u.button(submit).count(), 0);
        await u.shot("pending", 0, "待銀行結算");
      }
      await u.open(checker, query);
      if (!conflict) await required(u, submit);
      await u.fill({ decision: "reject", reason: "verify_original" });
      await u.click(proof);
      if (conflict) await rpc({ decide: "reject" });
      else u.drop((m, path) => path.endsWith("/resolution"));
      await u.click(submit);
      if (conflict) {
        await u.click("比較差異");
        assert.equal(await u.field("reason").inputValue(), "verify_original");
        await u.shot("conflict", 0, "competing_review");
        await u.click("重新套入仍有效內容");
        await u.click(submit);
        assert.equal((await u.api("reconciliation-items"))[0].version, 3);
      } else {
        assert(await u.button(submit).isDisabled());
        const [saved] = await u.api("reconciliation-items");
        assert.equal(saved.reason_code, "verify_original");
        await u.shot("lost", saved.version - row.version, "不可重送");
        await u.click("查詢原筆");
        assert.deepEqual(await u.api("reconciliation-items"), [saved]);
        await u.shot("resolved", saved.version - row.version);
      }
    });
  await scenario(2, "policy", async (u) => {
    await u.open(maker);
    await required(u, "試算並送核");
    await u.fill({ ...dates, policy: "not-approved" });
    await u.click("試算並送核");
    await u.shot("policy", (await u.api("period-closes")).length);
  });
  for (const reject of [false, true])
    await scenario(2, reject ? "return-run" : "recognition", async (u) => {
      const { invoice } = await rpc({ receipt: "1050", ended: "2026-01-16T00:00:00Z" });
      await u.open(maker);
      await u.fill(dates);
      await u.click("試算並送核");
      await u.open(checker, period);
      const label = "送出認列覆核",
        scope = form(u.button, label);
      if (!reject) {
        assert((await u.page.locator("article").textContent()).includes(invoice));
        await u.shot("terminated", undefined, "終止生效");
        await u.shot("review", undefined, "分錄預覽");
      }
      await u.fill({ decision: reject ? "reject" : "approve", reason: "reviewed" }, scope);
      await u.click(proof, scope);
      await u.click(label);
      await u.shot(reject ? "returned" : "posted", undefined, reject ? "已退回" : "借貸相符");
    });
  await scenario(2, "adjustment", async (u) => {
    await rpc({ closed: true });
    await u.open(maker, period);
    await u.shot("locked", undefined, "原期間已鎖定");
    const label = "送核關帳後補認列",
      scope = form(u.button, label);
    await u.fill({ policy: dates.policy, reason: "late_invoice" }, scope);
    await u.click(proof, scope);
    await u.click(label);
    await u.shot("adjust", undefined, "分錄預覽");
    await u.open(checker, period);
    const review = "送出認列覆核",
      reviewForm = form(u.button, review);
    await u.fill({ date: "2026-02-03", reason: "verified" }, reviewForm);
    await u.click(proof, reviewForm);
    await u.click(review);
    await u.shot("restated", undefined, "調整 1000 TWD");
  });
  await scenario(2, "export", async (u) => {
    const { journals, tax } = await rpc({ posted: true });
    await u.open(maker, period);
    const send = "匯出 " + journals.length + " 筆分錄";
    await u.fill({ accounts: "synthetic-accounts", tax }, form(u.button, send));
    await u.click(send);
    const [batch] = await u.api("accounting-exports");
    assert.equal(await u.button(send).count(), 0);
    await u.shot("export", (await u.api("accounting-exports")).length, "外部接收結果未知");
    await u.click(batch.id);
    const detail = u.page.locator('[aria-label="匯出批次明細"]');
    await u.click("查詢原筆", detail);
    await u.shot("query", (await u.api("accounting-exports")).length, "相同分錄不會重新匯出");
    const receipt = await rpc({ accept_export: batch.id, journals });
    await u.click("查詢原筆", detail);
    assert((await detail.textContent()).includes(receipt.acknowledgement_ref));
    const batches = await u.api("accounting-exports");
    assert.deepEqual(batches, [receipt]);
    await u.shot("ack", batches.length, "待覆核關帳版本");
  });
  await spending(scenario, rpc);
}
async function required(u, label) {
  await u.button(label).first().click();
  assert(await u.page.locator("input:invalid").count());
  await u.shot("required", 0);
}

async function spending(scenario, rpc) {
  await scenario(3, "voucher", async (u) => {
    await u.open(maker);
    await required(u, "建立請款草稿");
    const card = u.page.locator("article").first();
    await u.fill({ purpose: "合成資料授權" }, card);
    await u.click("建立請款草稿", card);
    const [p] = await u.api("payables");
    assert.equal(p.purpose, "合成資料授權");
    await u.open(maker, "item=" + p.payable_id);
    await u.shot("draft");
  });
  async function approved(u, index) {
    const voucher = (await u.api("payable-vouchers")).find((r) => r.voucher_id === u.world.vouchers[index]);
    const p = await u.api(
      "payables",
      { voucher_id: voucher.voucher_id, voucher_version: 1, purpose: "合成用途 " + index },
      0,
      maker,
    );
    const path = "payables/" + p.payable_id;
    await u.api(
      path + "/verification",
      { voucher_version: 1, acceptance_id: voucher.acceptance.acceptance_id, acceptance_version: 1 },
      1,
      maker,
    );
    await u.api(path + "/submission", {}, 2, maker);
    await u.api(path + "/approval", {}, 3);
    return p.payable_id;
  }
  await scenario(3, "duplicate", async (u) => {
    // Keep the original list open while a second session pays the same voucher.
    await u.open(maker);
    const card = u.page.locator("article").filter({ hasText: "data ·" });
    await u.fill({ purpose: "舊頁再次請款" }, card);
    const id = await approved(u, 0);
    const batch = await u.api(
      "payment-batches",
      { payable_ids: [id], planned_payment_date: "2026-12-31" },
      0,
      maker,
    );
    await u.api(
      "payment-batches/" + batch.id + "/approval",
      { decision: "approve", reason_code: "reviewed" },
      1,
    );
    await u.click("建立請款草稿", card);
    const originals = await u.api("payables");
    assert.equal(originals[0].payable_id, id);
    await u.shot("duplicate", originals.length, "PAYABLE_DUPLICATE_VOUCHER");
    await u.open(maker, "item=" + id);
    const link = await u.page.getByRole("link", { name: "原批次", exact: true }).first().getAttribute("href");
    assert(link.endsWith("item=" + batch.id));
    await u.shot("original", (await u.api("payment-batches")).length);
  });
  await scenario(3, "budget", async (u) => {
    const id = await approved(u, 0);
    const [p] = await u.api("payables");
    await u.open(maker, "tab=budgets");
    await u.fill({
      center: p.cost_center,
      category: p.expense_category,
      start: p.period_start,
      end: p.period_end,
      amount: "100.00",
      reason: "annual",
    });
    await u.click("登錄合成附件");
    await u.click("送核預算");
    await u.open(checker, "tab=budgets");
    await u.fill({ reason: "reviewed" });
    await u.click("送出覆核決定");
    await u.shot("budget");
    await u.open(maker, "tab=batches");
    await u.field("pay:" + id).check();
    await u.fill({ date: "2026-12-31" });
    await u.click("建立付款批次並送覆核");
    const { submissions } = await rpc({ rail: { status: "unknown" } });
    assert.equal(submissions.length, 0);
    await u.shot("blocked", (await u.api("payment-batches")).length, "PAYMENT_OVER_BUDGET");
  });
  for (const mode of ["lost", "return", "rail"])
    await scenario(3, mode, async (u) => {
      const id = await approved(u, 2);
      await u.open(maker, "tab=batches");
      await u.field("pay:" + id).check();
      await u.fill({ date: "2026-12-31" });
      const create = "建立付款批次並送覆核",
        decide = "送出批次決定";
      if (mode === "lost") u.drop((method) => method === "POST");
      await u.click(create);
      if (mode === "lost") {
        assert(await u.button(create).isDisabled());
        await u.shot("batch-lost", (await u.api("payment-batches")).length, "不可重送");
        await u.click("查詢原筆");
        assert.equal(await u.page.locator('[data-state="unknown"]').count(), 0);
        await u.shot("batch-back", (await u.api("payment-batches")).length);
        return;
      }
      const [batch] = await u.api("payment-batches"),
        search = "tab=batches&item=" + batch.id;
      if (mode === "rail") {
        await u.open(maker, search);
        assert.equal(await u.button(decide).count(), 0);
        await u.shot("maker", 0, "等待非製單人");
      }
      await u.open(checker, search);
      await u.fill({ decision: mode === "return" ? "return" : "approve", reason: "reviewed" });
      await u.click(decide);
      if (mode === "return") {
        const { submissions } = await rpc({ rail: { status: "unknown" } });
        assert.equal(submissions.length, 0);
        await u.shot("returned", submissions.length);
        return;
      }
      assert.equal((await u.button(decide).count()) + (await u.button("以原指令重送").count()), 0);
      await u.shot("rail", undefined, "不可再次付款");
      await u.click("查原出款");
      const confirmed = {
        status: "confirmed",
        reference: "r-1",
        bank_line_ref: "bank-77",
        settled_on: "2026-12-31",
      };
      const first = await rpc({ rail: confirmed });
      assert.equal(first.submissions.length, 1);
      await u.shot("inquiry", first.submissions.length, "不可再次付款");
      await u.click("查原出款");
      const after = await rpc({ rail: confirmed });
      assert.deepEqual(first.submissions, after.submissions);
      await u.shot("paid", after.submissions.length, "銀行 bank-77");
    });
  await scenario(3, "cost", async (u) => {
    const id = await approved(u, 0);
    await u.open(maker, "tab=costs");
    await u.page.locator("select").last().selectOption(id);
    await u.fill({ basis: "usage", target0: "signals", quantity0: "2", target1: "portfolio" });
    await u.click("建立分攤並送核");
    await u.shot("cost", undefined, "待歸集，缺依據");
    const card = u.page.locator("article").first();
    await card.getByText("補來源並重算").click();
    await u.fill({ quantity1: "1" }, card);
    await u.click("登錄合成附件", card);
    await u.click("另立方法版本", card);
    assert.match(await card.textContent(), /8000.00 TWD.*4000.00 TWD/);
    await u.open(checker, "tab=costs");
    await u.fill({ reason: "basis_checked" });
    await u.click("送出分攤決定");
    await u.shot("approved", undefined, "歷次方法");
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [action, out, context] = process.argv.slice(2);
  if (action === "capture") await capture(out, JSON.parse(context));
  else if (action === "bundle") {
    const { script, css } = await bundle();
    assert(css.length && script.includes("window.mount"));
    assert(!script.includes("process.env.NODE_ENV"));
  } else {
    assert.equal(action, "verify");
    verify(out, JSON.parse(readFileSync(join(out, "results.json"))), JSON.parse(context));
  }
}
