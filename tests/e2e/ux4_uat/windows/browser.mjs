// Headed Edge adaptation of apps/admin/tests/workbench.e2e.mjs. The runner owns the fixture.
import { recorder, replay } from "./replay_scenarios.mjs";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

export function localOrigin(value) {
  const port = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})$/.exec(value)?.[1];
  if (!port || +port < 1024 || +port > 65535 || value !== "http://127.0.0.1:" + port) {
    throw Error("Only the runner's IPv4 loopback listener is allowed");
  }
  return value;
}

async function readiness(origin) {
  for (let i = 0; i < 60; i++) {
    const response = await fetch(origin + "/health/ready", {
      redirect: "manual", signal: AbortSignal.timeout(2000),
    }).catch(() => null);
    if (!response) {
      await delay(250);
      continue;
    }
    assert.equal(response.status, 200);
    const { status, environment, provider_mode, loaded_modules } = await response.json();
    assert.equal(status, "ready");
    const ready = { environment, provider_mode, loaded_modules };
    assert.deepEqual(ready, { environment: "test", provider_mode: "synthetic", loaded_modules: 14 });
    return ready;
  }
  throw Error("Synthetic fixture unavailable");
}

async function visit(page, origin, role, path) {
  await page.goto(origin + "/admin/?as=" + role + "#" + path);
  assert.equal(await page.locator(".identity select").inputValue(), role);
}

async function smoke(page, origin, record, records) {
  const work = origin + "/api/v1/work-items";
  await page.route(work, route => route.fulfill({
    status: 503, json: { code: "SYNTHETIC_WORKBENCH_FAULT", correlation_id: "workbench-browser-retry" },
  }), { times: 1 });
  await visit(page, origin, "service-agent", "/work");
  await page.getByRole("heading", { name: "工作清單載入失敗", exact: true }).waitFor();
  assert.equal(await page.getByText("目前沒有符合條件的工作", { exact: true }).count(), 0);
  await page.getByRole("button", { name: "重新載入", exact: true }).click();
  const filter = page.getByRole("combobox", { name: "顯示狀態" });
  await filter.selectOption("completed");
  const cards = page.getByRole("article").filter({ hasText: "合成瀏覽器驗收案件 " });
  await cards.nth(11).waitFor();
  assert.equal(await cards.count(), 12);
  await record("WB-retry", { fault: 503, completed: await cards.count() });

  const row = cards.last();
  const target = await row.getAttribute("id");
  assert.ok(target?.startsWith("support:"));
  await row.getByRole("button", { name: "開啟工作" }).focus();
  const before = await page.evaluate(() => Math.round(window.scrollY));
  assert.ok(before > 500);
  await page.keyboard.press("Enter");
  const detail = "#/support/" + target.slice("support:".length);
  await page.waitForURL(url => url.hash === detail);
  await page.getByRole("link", { name: "跳到主要內容", exact: true }).focus();
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => document.activeElement?.id === "main");
  assert.equal(new URL(page.url()).hash, detail);
  await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
  await page.waitForURL(url => url.hash === "#/work");
  await page.waitForFunction(({ target, before }) =>
    document.activeElement?.id === target && Math.abs(window.scrollY - before) <= 2, { target, before });
  assert.equal(await filter.inputValue(), "completed");
  await record("WB-return", {
    before, after: await page.evaluate(() => Math.round(window.scrollY)),
    filter: await filter.inputValue(), focus: "original-row", keys: ["Enter", "Enter"],
  });

  await visit(page, origin, "delivery-operator", "/work");
  await filter.selectOption("unknown_external_result");
  const pending = page.getByRole("article").filter({ hasText: "確認訊號交付結果" });
  const unknown = records ? pending.and(page.locator('[id="delivery:' + records.recovery.unknown[0] + '"]')) : pending;
  await unknown.waitFor();
  assert.match(await unknown.innerText(), /查詢原交付/);
  const id = await unknown.getAttribute("id");
  assert.ok(id?.startsWith("delivery:"));
  const delivery = id.slice("delivery:".length);
  await unknown.getByRole("button", { name: "開啟工作" }).click();
  await page.waitForURL(url => url.hash === "#/deliveries?delivery=" + delivery);
  await page.getByText("結果未明，僅查詢原交付，不重送。", { exact: true }).waitFor();
  await page.locator(".m09-panel p").filter({ hasText: "交付 " + delivery }).scrollIntoViewIfNeeded();
  await record("WB-delivery", { filter: "unknown_external_result", target: "original-delivery" });

  const [response] = await Promise.all([page.waitForResponse(work), visit(page, origin, "member-a", "/work")]);
  assert.equal(response.status(), 403);
  await page.getByRole("heading", { name: "沒有工作台權限", exact: true }).waitFor();
  await record("WB-denied", { identity: "member-a", status: response.status() });
}

export function manualTarget(task, records, param) {
  if (param && (task.frame !== "F03" || param !== records.upgrade.assessment)) return null;
  return [task.role, task.path.replace(":id", records.upgrade.assessment)];
}

export function handoffs(records) {
  const { standard, upgrade, support, finance, model } = records;
  return new Map([
    ["upgrade", ["member-a", "/applications/" + upgrade.application_id]],
    ["rejected", ["member-a", "/applications/" + upgrade.rejected]],
    ["contract", ["contract-operator", "/contracts/" + standard.contract_id]],
    ["return", ["service-agent-2", "/support/" + support.case_id]],
    ["assign", ["service-supervisor", "/support/" + support.complaint]],
    ["draft", ["analyst", "/reviews/" + records.draft]],
    ["review", ["analyst-reviewer", "/reviews/" + records.draft]],
    ["compliance", ["compliance-reviewer", "/reviews/" + records.draft]],
    ["signed", ["analyst", "/report-versions/" + model.version + "/sign"]],
    ["audience", ["service-agent", "/publications/" + model.publication]],
    ["model", ["delivery-operator", "/deliveries?delivery=" + model.delivery]],
    ["private", ["delivery-operator", "/deliveries?delivery=" + records.private.delivery]],
    ["checker", ["finance-checker", "/finance/refunds/" + finance.pending]],
    ["execute", ["refund-service", "/finance/refunds/" + finance.pending]],
    ["refund", ["finance-operator", "/finance/refunds/" + finance.refund_id]],
    ["finance", ["finance-operator", "/operations/jobs"]],
    ["takeover", ["finance-checker", "/operations/jobs"]],
    ["referral", ["finance-operator", "/aml/cases"]],
  ]);
}

async function scenario(page, origin, key, data) {
  const { X6, midnight } = data;
  const [first, second, end] = midnight.dates;
  const routes = new Map([
    ["X6", ["compliance-reviewer", "/report-versions/" + X6.version + "/sign"]],
    ["kpi", ["compliance-reviewer", "/crm/funnel"]],
    ["history", ["analyst-reviewer", "/operations/jobs"]],
    ["reviewer", ["analyst-reviewer", "/crm/funnel"]],
    ["before", ["finance-operator", "/crm/funnel", first, second]],
    ["after", ["finance-operator", "/crm/funnel", second, end]],
    ["midnight", ["finance-operator", "/crm/funnel", first, end]],
    ["revenue", ["finance-operator", "/finance/revenue"]],
  ]);
  if (!routes.has(key)) return console.log("scenario", [...routes.keys()].join(" | "));
  const [role, path, start, stop] = routes.get(key);
  console.log(role, path, role === "finance-operator" ? midnight : X6);
  await visit(page, origin, role, path);
  if (start) {
    const controls = page.locator(".analytics-controls");
    await controls.getByLabel("資料模式").selectOption("module_data");
    await controls.getByLabel("起始日").fill(start);
    await controls.getByLabel("結束日（不含）").fill(stop);
    await controls.getByRole("button", { name: "套用" }).click();
    console.log(start, "至", stop, "（不含）。等待快照更新後展開財務紀錄與分攤依據。");
  }
}

async function manual(page, origin, record, scenarios, records, recordsHash) {
  const guide = JSON.parse(readFileSync("instructions.json", "utf8"));
  const originals = handoffs(records);
  console.log("records", JSON.stringify(records));
  const observations = { records_sha256: recordsHash, items: [] };
  writeFileSync("observations.json", JSON.stringify(observations), { flag: "wx" });
  console.log("start ID | scenario", [...originals.keys()].join(" | "));
  const plan = JSON.parse(readFileSync("plan.json", "utf8"));
  const recovery = "/api/v1/operations/recovery/" + scenarios.X6.signature;
  const paths = new Set([recovery, recovery + "/actions", "/api/v1/report-versions/" + scenarios.X6.version]);
  page.on("response", response => {
    const path = new URL(response.url()).pathname;
    if (paths.has(path)) console.log("X6", response.request().method(), path, response.status());
  });
  const input = createInterface({ input: process.stdin });
  input.on("SIGINT", () => input.close());
  console.log("scenario X6 | kpi | reviewer | history | before | after | midnight | revenue");
  console.log("show ID | open F01 | capture ID | fail ID | skip ID | finish");
  try {
    for await (const line of input) {
      if (line.trim() === "finish") return;
      const [action, id, param, extra] = line.trim().split(/\s+/);
      if (action === "scenario" && !param) {
        if (originals.has(id)) await visit(page, origin, ...originals.get(id));
        else await scenario(page, origin, id, scenarios);
        continue;
      }
      if (extra || !Object.hasOwn(plan, id) || (param && !(action === "open" && id === "F03"))) {
        console.log("Unknown case. Use run_windows.py --list for IDs.");
        continue;
      }
      const item = plan[id];
      console.log(id, item.check, item.frames ?? item.path, item.role ?? "");
      if (item.prototype) continue;
      const task = guide[id];
      const refs = Object.fromEntries(task.records.map(key => [key, records[key]]));
      console.log(JSON.stringify({ id, ...task, refs }));
      if (action === "show") continue;
      if (action === "start" || (action === "open" && item.path)) {
        const target = manualTarget(task, records, param);
        if (!target) console.log("Use this run's assessment ID or start F03.");
        else await visit(page, origin, ...target);
      } else if (["capture", "fail", "skip"].includes(action)) {
        const { extent, ...pos } = await page.evaluate(() => {
          const grid = document.querySelector(".recovery-scroll");
          return {
            focus: document.activeElement.tagName, focusVisible: document.activeElement.matches(":focus-visible"),
            pageY: Math.round(window.scrollY),
            extent: grid ? [Math.max(0, document.documentElement.scrollHeight - innerHeight),
              grid.scrollWidth - grid.clientWidth, grid.scrollHeight - grid.clientHeight] : null,
            tableXY: grid ? [Math.round(grid.scrollLeft), Math.round(grid.scrollTop)] : null,
          };
        });
        const role = await page.locator(".identity select").inputValue();
        await record(id, { ...pos, state: { capture: "captured", fail: "failed", skip: "skipped" }[action] });
        observations.items.push({ id, action, role, extent, image: "manual-" + (observations.items.length + 1) + ".png" });
        writeFileSync("observations.json", JSON.stringify(observations));
      } else {
        console.log("Use open F01, open F03 <synthetic UUID> or open KPI-<metric>.");
      }
    }
    process.exitCode = 130;
    throw Error("Manual capture interrupted");
  } finally {
    input.close();
  }
}

async function main(origin, folder, mode) {
  localOrigin(origin);
  assert.equal(process.platform, "win32");
  assert.ok(["manual", "smoke", "replay"].includes(mode));
  const { chromium } = createRequire(resolve("apps/admin/package.json"))("playwright");
  const evidence = {
    origin, channel: "msedge", platform: process.platform, viewport: [1440, 900],
    outcome: "running", checks: {}, manual: [], images: {},
  };
  const save = () => {
    const name = join(folder, "browser.json");
    writeFileSync(name + ".tmp", JSON.stringify(evidence, null, 2));
    renameSync(name + ".tmp", name);
  };
  let browser;
  let unhealthy = false;
  try {
    evidence.ready = await readiness(origin);
    browser = await chromium.launch({ channel: "msedge", headless: false, args: ["--no-proxy-server"] });
    evidence.edge = browser.version();
    save();
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 }, locale: "zh-TW", serviceWorkers: "block", acceptDownloads: false,
    });
    // Do not let the browser follow redirects or carry synthetic headers off-origin.
    await context.route("**/*", async route => {
      try {
        const url = new URL(route.request().url());
        assert.ok(url.origin === origin && !url.username && !url.password);
        const response = await route.fetch({ maxRedirects: 0 });
        assert.ok(response.status() < 300 || response.status() >= 400);
        await route.fulfill({ response });
      } catch {
        unhealthy = true;
        await route.abort().catch(() => {});
      }
    });
    await context.routeWebSocket("**/*", socket => socket.close());
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    assert.match(await page.evaluate(() => navigator.userAgent), / Edg\/\d+/);
    // CDP may return the Chromium build. Read the Edge brand on the trustworthy loopback origin.
    await page.goto(origin + "/health/ready");
    evidence.edge = await page.evaluate(async () => {
      const hints = await navigator.userAgentData.getHighEntropyValues(["fullVersionList"]);
      return hints.fullVersionList?.find(entry => entry.brand === "Microsoft Edge")?.version;
    });
    assert.match(evidence.edge, /^\d+\.\d+\.\d+\.\d+$/);
    save();
    page.on("pageerror", () => { unhealthy = true; });
    page.on("crash", () => { unhealthy = true; });
    const screenshot = async name => {
      assert.ok(!unhealthy && new URL(page.url()).origin === origin);
      const png = await page.screenshot({ mask: [
        page.locator('input[type="password"], input[autocomplete="one-time-code"]'),
        page.getByLabel("資格憑證 ID"),
        page.locator(".m07-panel dl, .m07-panel section, .recovery-detail small"),
        page.locator(".recovery-facts dd:nth-of-type(n+3):nth-of-type(-n+6)"),
        page.locator(".recovery-facts dd:nth-of-type(8), .recovery-facts dd:nth-of-type(9)"),
      ] });
      writeFileSync(join(folder, name), png, { flag: "wx" });
      evidence.images[name] = createHash("sha256").update(png).digest("hex");
      console.log(name);
    };
    const capture = async (id, data) => {
      const name = data.state ? "manual-" + (evidence.manual.length + 1) + ".png" : id + ".png";
      await screenshot(name);
      if (data.state) evidence.manual.push({ id, ...data });
      else evidence.checks[id] = data;
      save();
    };
    const source = mode === "manual" ? readFileSync("records.json") : null;
    const records = source && JSON.parse(source.toString("utf8"));
    await smoke(page, origin, capture, records);
    if (mode !== "smoke") {
      evidence.scenarios = JSON.parse(readFileSync("scenarios.json", "utf8"));
      save();
      if (mode === "manual") {
        await manual(page, origin, capture, evidence.scenarios, records, createHash("sha256").update(source).digest("hex"));
      } else {
        const plan = JSON.parse(readFileSync("replay.json", "utf8"));
        evidence.replay = {};
        const snap = key => screenshot(key + ".png");
        const step = recorder(plan, evidence.replay, save, snap);
        await replay(page, key => scenario(page, origin, key, evidence.scenarios), evidence.scenarios, step, snap);
        assert.deepEqual(Object.keys(evidence.replay), Object.keys(plan));
      }
    }
    assert.ok(!unhealthy && !page.isClosed());
    assert.ok(evidence.manual.every(row => row.state === "captured"));
    evidence.outcome = "finished";
  } catch (error) {
    evidence.outcome = process.exitCode === 130 ? "interrupted" : "failed";
    throw error;
  } finally {
    try { save(); } finally { await browser?.close(); }
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  main(...process.argv.slice(2)).catch(() => {
    console.error("Edge capture failed or interrupted. Keep partial evidence.");
    process.exitCode ||= 1;
  });
}
