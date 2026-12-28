// S13.1 to S13.3 from the formal admin entry, in a copy with pricing-host.patch applied.
//
//   node tests/modules/pricing/ux5-workspace-browser.mjs dom
//   node tests/modules/pricing/ux5-workspace-browser.mjs chrome <new output directory>   (hosted runner only)
//
// Both run the same cases. dom mounts App in jsdom over an in-process client and proves behaviour, not
// layout. chrome uses the built admin site, a loopback server and real HTTP, and keeps the screenshots.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const repo = fileURLToPath(new URL("../../../", import.meta.url));
const host = "tests/modules/pricing/test_ux5_workspace_host.py";
const env = { ...process.env, PYTHONPATH: [".", "apps/api/src"].join(delimiter), PYTHONDONTWRITEBYTECODE: "1" };
const PLAN = "S13.1 服務方案及容量", ASSESS = "S13.2 內部評估", QUOTE = "S13.3 報價與客戶決定";
const READ = "讀取最新報價", RELOAD = "重新取得原件";

// The fifteen states of S13.1 to S13.3 by design name, then the shared negative and recovery cases.
const cases = [
  { id: "S13.1-draft", state: "草案", async run(ui) {
    await ui.open("sales", await ui.scenario("draft"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/方案草案/, /草案不能對客採用/, /尚缺 · .*承接上限/);
  } },
  { id: "S13.1-effective", state: "有效", async run(ui) {
    await ui.open("sales", await ui.scenario("effective"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/· 可承接/, /核定人/, /業務可選用/, /生效期間/);
  } },
  { id: "S13.1-capacity", state: "容量不足", async run(ui) {
    await ui.open("sales", await ui.scenario("capacity"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/· 容量不足/, /可承接日期 2027-03-01/, /依登記順序候補/, /共用研究分攤 50 TWD/, /不強制變更既有契約/);
  } },
  { id: "S13.1-lapsed", state: "版本失效", async run(ui) {
    await ui.open("sales", await ui.scenario("superseded"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/· 已到期/, /已簽契約不會因方案下架自動終止/);
  } },
  { id: "S13.1-failed", state: "載入失敗", async run(ui) {
    await ui.open("sales", await ui.scenario("outage"));
    await ui.press(PLAN);
    await ui.act("outage", { on: true });
    await ui.press("查詢方案原件");
    await ui.see(/方案查詢失敗/, /無法確認有效價格與容量，取得原版本前不可提出新報價/);
    await ui.shot("S13.1-failed");
    await ui.act("outage", { on: false });
    await ui.press("重新載入");
    await ui.see(/· 可承接/);
    await ui.shot("S13.1-recovered");
  }, shots: ["S13.1-failed", "S13.1-recovered"] },
  { id: "S13.2-trial", state: "僅可試算", async run(ui) {
    await ui.open("sales", await ui.scenario("trial"));
    await ui.press(ASSESS);
    await ui.see(/僅可試算 · 個別固定報價政策尚未核定/, /預期貢獻差額/, /保存本次假設與選擇/);
    await ui.press("保存試算");
    await ui.see(/已保存內部試算 · 版本 1/);
    await ui.shot("S13.2-trial");
    await ui.press(QUOTE);
    await ui.see(/個別報價政策未核定，僅供內部試算/);
    await ui.lacks("建立固定報價");
  }, shots: ["S13.2-trial"] },
  { id: "S13.2-unknown", state: "資料未知", async run(ui) {
    await ui.open("sales", await ui.scenario("unknown"));
    await ui.press(ASSESS);
    await ui.see(/來源未知，無可用試算/, /客戶主動需求/);
  } },
  { id: "S13.2-declining", state: "預期效益下降", async run(ui) {
    await ui.open("sales", await ui.scenario("declining"));
    await ui.press(ASSESS);
    await ui.see(/-220\.0 TWD · 預期效益下降/, /請比較原價與其他核定方案/, /客戶實際投資結果：未知/);
  } },
  { id: "S13.2-band", state: "超出授權帶", async run(ui) {
    await ui.open("sales", await ui.scenario("band"));
    await ui.press(ASSESS);
    await ui.see(/超出授權帶 · 須由 上級核決者（合成） 核決，業務不可自行突破/);
  } },
  { id: "S13.2-changed", state: "客戶需求已變", async run(ui) {
    await ui.open("sales", await ui.scenario("changed"));
    await ui.press(ASSESS);
    await ui.see(/客戶需求或來源已變/, /版本 1 不適用於目前資料。舊快照保留/);
  } },
  { id: "S13.3-pending", state: "待核准", async run(ui) {
    const id = await ui.scenario("journey");
    await ui.open("sales", id);
    await ui.see(/報價類型 · 新增服務/);
    await ui.press("建立固定報價");
    await ui.see(/狀態版 1.* · 待核准/);
    await ui.act("clear");
    await ui.reload(1);
    await ui.press(READ);
    await ui.see(/授權帶內 · 核決者 業務主管（合成）/, /待決理由 · 尚無此版的核決原件/, /尚無核決紀錄/);
    await ui.shot("S13.3-pending");

    await ui.act("sign", { action: "return", reason: "金額與內容不符" });
    await ui.open("sales-supervisor", id);
    await ui.press(READ, "退回修訂");
    await ui.see(/狀態版 2.*已退回，請修訂新版本/);
    await ui.shot("S13.3-returned");

    await ui.act("terms", { amount: "37000.00" });
    await ui.open("sales", id);
    await ui.press(READ, "建立修訂版");
    await ui.see(/條件版 2 · 待核准/);
    await ui.act("clear");
    await ui.reload(3);
    await ui.press(READ);
    await ui.see(/amount · 36000\.00 → 37000\.00/);
    await ui.shot("S13.3-revised");

    await ui.act("sign");
    await ui.open("sales-supervisor", id);
    await ui.press(READ, "核准此版");
    await ui.see(/狀態版 4.*待客戶決定/);

    await ui.open("contract-operator", id);
    await ui.lacks(PLAN, ASSESS);
    await ui.press("預覽對客報價");
    await ui.see(/對客報價預覽/, /每年 37000\.00 TWD/);
    for (const secret of ["合成內部理由", "synthetic-band", "核決者", "留存機率", "預期貢獻"]) await ui.hides(secret);
    await ui.shot("S13.3-preview");
    await ui.press("送出此版報價");
    await ui.see(/已登記送出，待核對原回執/);
    await ui.shot("S13.3-sent");
  }, shots: ["S13.3-pending", "S13.3-returned", "S13.3-revised", "S13.3-preview", "S13.3-sent"] },
  { id: "S13.3-awaiting", state: "待客戶決定", async run(ui) {
    await ui.open("sales", await ui.scenario("awaiting"));
    await ui.press(READ);
    await ui.see(/待客戶決定/, /回執順序：已送達/, /尚無接受回執/);
  } },
  { id: "S13.3-accepted", state: "接受但尚未成立", async run(ui) {
    const id = await ui.scenario("accepted");
    await ui.open("contract-operator", id);
    await ui.press("重查接受證據");
    await ui.see(/同版接受證據有效，待 UC-04 重驗/, /尚待確認 · .*客戶簽署.*公司承接.*付款條件.*契約生效/);
    await ui.shot("S13.3-accepted");
    await ui.press("查看申辦");
    await ui.at(/#\/applications\/[0-9a-f-]{36}$/);
  }, shots: ["S13.3-accepted"] },
  { id: "S13.3-rejected", state: "拒絕／過期", async run(ui) {
    await ui.open("sales", await ui.scenario("rejected"));
    await ui.press(READ);
    await ui.see(/客戶已拒絕/, /客戶拒絕理由：太貴/, /現行服務與權益不變/);
    await ui.shot("S13.3-rejected");
    await ui.open("sales", await ui.scenario("expired"));
    await ui.press(READ);
    await ui.see(/報價已過期/, /現行服務與權益不變/);
    await ui.shot("S13.3-expired");
  }, shots: ["S13.3-rejected", "S13.3-expired"] },
  { id: "S13.3-unknown", state: "回執未知", async run(ui) {
    await ui.open("sales", await ui.scenario("receipt-unknown"));
    await ui.press(READ);
    await ui.see(/結果未知/, /確認未成立前不可重送/, /查詢原筆/);
    await ui.shot("S13.3-unknown");
    await ui.act("receipt", { outcome: "accepted" });
    await ui.reload(6);
    await ui.press(READ);
    await ui.see(/收到接受回執/);
  }, shots: ["S13.3-unknown"] },
  { id: "denied", async run(ui) {
    await ui.open("sales-2", await ui.scenario("awaiting"));
    await ui.see(/無權查閱此案的定價資料，或查無此案/);
    await ui.lacks(READ);
  } },
  { id: "restricted", async run(ui) {
    await ui.open("sales", await ui.scenario("restricted"));
    await ui.press(ASSESS);
    await ui.see(/此資料用途受限，無法顯示試算/);
  } },
  { id: "conflict", async run(ui) {
    await ui.open("sales", await ui.scenario("awaiting"));
    await ui.act("receipt", { outcome: "read" });
    await ui.press(READ);
    await ui.see(/他人已修改此物件/);
  } },
  { id: "contact", async run(ui) {
    await ui.open("sales-2", await ui.scenario("refused"));
    await ui.see(/客戶已拒絕同一服務或設有聯絡限制/);
    await ui.press("建立固定報價");
    await ui.see(/合併重複機會，取得新的有效要求後再提出。 參考代碼/);
  } },
];

function check(patterns, text) {
  return patterns.filter(pattern => !pattern.test(text));
}

async function bridge(cwd, listen) {
  const child = spawn("python3", ["-B", "-u", host, "serve", ...(listen ? ["--listen"] : [])],
    { cwd, env, stdio: ["pipe", "pipe", "inherit"] });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let turn = Promise.resolve();
  async function receive() {
    const line = await lines.next();
    assert.ok(!line.done, "the platform bridge closed early");
    return JSON.parse(line.value);
  }
  const { origin } = await receive();
  return { origin,
    ask(body) {
      const reply = turn.then(() => { child.stdin.write(JSON.stringify(body) + "\n"); return receive(); });
      turn = reply.catch(() => {});
      return reply;
    },
    async close() {
      child.stdin.end();
      if (child.exitCode === null) await new Promise(resolve => child.once("close", resolve));
      assert.equal(child.exitCode, 0);
    } };
}

function steps(platform, driver, exchanges) {
  let name;
  return { ...driver, exchanges,
    async scenario(next) {
      name = next;
      return (await platform.ask({ do: "scenario", name })).id;
    },
    act: (action, options) => platform.ask({ do: action, name, ...options }),
    async press(...names) { for (const item of names) await driver.click(item); },
    async reload(version) {
      await driver.click(RELOAD);
      await driver.see(new RegExp("工作來源 · 狀態版 " + version + "（"));
    } };
}

async function domDriver(copy, platform, exchanges) {
  const admin = join(copy, "apps/admin");
  const require = createRequire(join(repo, "apps/admin/package.json"));
  const { JSDOM } = require("jsdom");
  const dom = new JSDOM("<!doctype html><main></main>", { url: "http://127.0.0.1/admin/" });
  const { window } = dom;
  Object.assign(globalThis, { window, document: window.document });
  window.confirm = () => true;
  const { createElement } = require("react");
  const { createRoot } = require("react-dom/client");
  const [bundle] = await require("vite").build({ root: admin, configFile: false, logLevel: "error",
    build: { write: false, lib: { entry: "src/App.tsx", formats: ["cjs"] },
      rolldownOptions: { external: ["react", "react/jsx-runtime"] } } });
  const compiled = {};
  Function("require", "exports", bundle.output.find(item => item.type === "chunk").code)(require, compiled);
  globalThis.fetch = async (path, init = {}) => {
    const headers = Object.fromEntries(new Headers(init.headers));
    const wire = await platform.ask({ do: "http", method: init.method ?? "GET", path, headers, body: init.body });
    if (path.includes("/pricing/")) exchanges.push({ method: init.method ?? "GET", path, status: wire.status });
    return new Response(Buffer.from(wire.body, "base64"), { status: wire.status, headers: wire.headers });
  };
  let root;
  const area = () => window.document.querySelector('[aria-label="定價工作區"]') ?? window.document.querySelector("#main");
  const visible = node => !node.closest("[hidden]");
  function text() {
    const copyOf = area()?.cloneNode(true);
    copyOf?.querySelectorAll("[hidden]").forEach(node => node.remove());
    return copyOf?.textContent ?? "";
  }
  const button = name => [...(area()?.querySelectorAll("button") ?? [])].find(b => visible(b) && b.textContent === name && !b.disabled);
  async function until(test, describe) {
    for (let i = 0; i < 400; i++) {
      if (test()) return;
      await delay(25);
    }
    assert.fail(describe() + "\n" + text());
  }
  return {
    async open(persona, id) {
      root?.unmount();
      dom.reconfigure({ url: `http://127.0.0.1/admin/?as=${persona}#/crm/opportunities/${id}` });
      root = createRoot(window.document.querySelector("main"));
      root.render(createElement(compiled.App));
      await until(() => /定價工作區|無權查閱此案/.test(text()), () => "the workspace did not open for " + persona);
    },
    async click(name) {
      await until(() => button(name), () => "no enabled button " + name);
      button(name).click();
    },
    see: (...patterns) => until(() => !check(patterns, text()).length, () => "missing " + check(patterns, text()).join(" ")),
    async lacks(...names) { for (const name of names) assert.ok(!button(name), "unexpected button " + name); },
    async hides(secret) { assert.ok(!text().includes(secret), "exposed " + secret); },
    at: pattern => until(() => pattern.test(window.location.href), () => "still at " + window.location.href),
    async shot() {},
    async close() { root?.unmount(); window.close(); },
  };
}

async function chromeDriver(platform, exchanges, folder, images) {
  const require = createRequire(join(repo, "apps/admin/package.json"));
  const browser = await require("playwright").chromium.launch({ channel: "chrome", args: ["--no-proxy-server"] });
  const page = await browser.newPage({ locale: "zh-TW", timezoneId: "Asia/Taipei", serviceWorkers: "block",
    viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(15000);
  const problems = [];
  page.on("pageerror", error => problems.push(error.name));
  page.on("dialog", dialog => dialog.accept());
  page.on("response", async response => {
    const request = response.request(), url = new URL(response.url());
    if (!url.pathname.includes("/pricing/")) return;
    const entry = { method: request.method(), path: url.pathname + url.search, status: response.status(),
      request: request.postData(), response: null };
    exchanges.push(entry);
    entry.response = await response.json().catch(() => null);
  });
  await page.route("**/*", route => {
    if (new URL(route.request().url()).origin === platform.origin) return route.continue();
    problems.push("external request");
    return route.abort();
  });
  async function area() {
    const workspace = page.locator('[aria-label="定價工作區"]');
    return await workspace.count() ? workspace : page.locator("#main");
  }
  const button = async name => (await area()).getByRole("button", { name, exact: true });
  let last;
  return { problems,
    async open(persona, id) {
      // A hash change alone keeps the previous identity. Load the entry again for each person.
      await page.goto("about:blank");
      await page.goto(`${platform.origin}/admin/?as=${persona}#/crm/opportunities/${id}`);
      await page.getByText(/^定價工作區$|無權查閱此案的定價資料/).first().waitFor();
    },
    click: async name => (await button(name)).click(),
    async see(...patterns) {
      for (let i = 0; ; i++) {
        const missing = check(patterns, (await (await area()).innerText()).replace(/\s*\n\s*/g, " "));
        if (!missing.length) break;
        assert.ok(i < 60, "missing " + missing.join(" "));
        await delay(250);
      }
      last = patterns[0];
    },
    async lacks(...names) { for (const name of names) assert.equal(await (await button(name)).count(), 0, "unexpected button " + name); },
    async hides(secret) { assert.ok(!(await (await area()).innerText()).includes(secret), "exposed " + secret); },
    at: pattern => page.waitForURL(pattern),
    async shot(id) {
      const whole = await area(), found = whole.getByText(last).first();
      await (await found.count() ? found : whole).evaluate(node => node.scrollIntoView({ block: "center" }));
      const bytes = await page.screenshot({ path: join(folder, `work-${id}.png`) });
      assert.deepEqual([bytes.readUInt32BE(16), bytes.readUInt32BE(20)], [1440, 900]);
      images[id] = createHash("sha256").update(bytes).digest("hex");
    },
    async close() { await browser.close(); },
  };
}

async function main(mode, folder) {
  assert.ok(["dom", "chrome"].includes(mode), "usage: dom | chrome <directory>");
  const chrome = mode === "chrome";
  assert.ok(!chrome || (process.env.GITHUB_ACTIONS === "true" && process.env.RUNNER_ENVIRONMENT === "github-hosted"),
    "the browser and its loopback server run only on a hosted runner");
  assert.equal(new Set(cases.filter(item => item.state).map(item => item.state)).size, 15);
  if (chrome) mkdirSync(folder, { recursive: true });
  const copy = mkdtempSync(join(tmpdir(), "pricing-host-"));
  const exchanges = [], images = {}, passed = [], failed = [];
  let platform, driver;
  try {
    execFileSync("python3", ["-B", host, "assemble", copy], { cwd: repo, env, stdio: "inherit" });
    if (chrome) execFileSync("npm", ["run", "build", "--prefix", "apps/admin"], { cwd: copy, stdio: "inherit" });
    platform = await bridge(copy, chrome);
    driver = chrome ? await chromeDriver(platform, exchanges, folder, images) : await domDriver(copy, platform, exchanges);
    const ui = steps(platform, driver, exchanges);
    for (const item of cases) {
      const from = exchanges.length;
      try {
        await item.run(ui);
        if (!item.shots) await ui.shot(item.id);
        assert.ok(exchanges.length > from, "no pricing request was observed");
        passed.push({ id: item.id, state: item.state ?? null, requests: exchanges.length - from,
          images: item.shots ?? [item.id] });
      } catch (error) {
        failed.push({ id: item.id, state: item.state ?? null, error: String(error?.message ?? error).slice(0, 1500) });
        await platform.ask({ do: "outage", on: false });
      }
    }
    const effects = await platform.ask({ do: "effects" });
    const summary = { mode, total: cases.length, states: 15, passed: passed.length, failed: failed.length, skipped: 0,
      not_run: 0, effects, problems: driver.problems ?? [] };
    if (chrome) {
      const git = (...args) => execFileSync("git", args, { cwd: repo, encoding: "utf8" }).trim();
      writeFileSync(join(folder, "browser.json"), JSON.stringify(exchanges, null, 2));
      writeFileSync(join(folder, "receipt.json"), JSON.stringify({ ...summary, head: git("rev-parse", "HEAD"),
        patch: createHash("sha256").update(execFileSync("git", ["show", "HEAD:project/ux-v5-evidence/UX5-PRICING/pricing-host.patch"],
          { cwd: repo })).digest("hex"), run: process.env.GITHUB_RUN_ID, attempt: process.env.GITHUB_RUN_ATTEMPT,
        viewport: "1440x900", cases: passed, failures: failed, images }, null, 2));
    }
    console.log(JSON.stringify({ ...summary, failures: failed }, null, 2));
    assert.deepEqual(failed, []);
    assert.deepEqual(summary.problems, []);
    assert.deepEqual([effects.unchanged, effects.failures], [true, 0]);
  } finally {
    await driver?.close();
    await platform?.close();
    rmSync(copy, { recursive: true, force: true });
  }
}

await main(...process.argv.slice(2));
