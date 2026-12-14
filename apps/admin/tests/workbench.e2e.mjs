import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const tests = path.dirname(fileURLToPath(import.meta.url));
const admin = path.resolve(tests, "..");
const repo = path.resolve(admin, "../..");
const evidence = process.env.LONGHAO_ACCEPTANCE_EVIDENCE ?? await mkdtemp(path.join(tmpdir(), "longhao-workbench-"));
await mkdir(evidence, { recursive: true });
const port = process.env.LONGHAO_WORKBENCH_TEST_PORT ?? "18174";
const origin = "http://127.0.0.1:" + port;
const env = {
  ...process.env,
  LONGHAO_ENV: "test",
  LONGHAO_BIND_HOST: "127.0.0.1",
  LONGHAO_SYNTHETIC_PROVIDERS: "true",
  LONGHAO_ADMIN_ROOT: path.join(admin, "dist"),
  PYTHONPATH: [path.join(repo, "apps", "api", "src"), repo].join(path.delimiter),
  PYTHONIOENCODING: "utf-8",
};
const server = spawn(process.env.LONGHAO_ACCEPTANCE_PYTHON ?? "python", [path.join(tests, "serve-workbench.py"), port], {
  cwd: repo, env, windowsHide: true, stdio: ["ignore", "ignore", "pipe"],
});
let serverFailure;
let logs = "";
server.on("error", error => { serverFailure = error; });
server.stderr.on("data", data => { logs = (logs + data.toString()).slice(-4000); });

let browser;
try {
  const timeout = Date.now() + 45000;
  while (!(await fetch(origin + "/health/ready").then(response => response.ok, () => false))) {
    if (serverFailure || server.exitCode !== null || Date.now() > timeout) {
      throw serverFailure ?? new Error(logs || "Synthetic Workbench server unavailable");
    }
    await delay(250);
  }
  browser = await chromium.launch({ headless: true, channel: "chrome" });
  const page = await browser.newPage({ locale: "zh-TW", viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));

  await page.route("**/api/v1/work-items", route => route.fulfill({
    status: 503, json: { code: "SYNTHETIC_WORKBENCH_FAULT", correlation_id: "workbench-browser-retry" },
  }), { times: 1 });
  await page.goto(origin + "/admin/?as=service-agent#/work");
  await page.getByRole("heading", { name: "工作清單載入失敗", exact: true }).waitFor();
  assert.equal(await page.getByText("目前沒有符合條件的工作", { exact: true }).count(), 0);
  await page.getByRole("button", { name: "重新載入", exact: true }).click();

  const filter = page.getByRole("combobox", { name: "顯示狀態" });
  await filter.selectOption("completed");
  const cards = page.getByRole("article").filter({ hasText: "合成瀏覽器驗收案件 " });
  await cards.nth(11).waitFor();
  assert.equal(await cards.count(), 12);
  const row = cards.last();
  const target = await row.getAttribute("id");
  assert.ok(target?.startsWith("support:"));
  const opener = row.getByRole("button", { name: "開啟工作" });
  await opener.focus();
  const previousScroll = await page.evaluate(() => window.scrollY);
  assert.ok(previousScroll > 500);
  await page.keyboard.press("Enter");
  await page.waitForURL(/#\/support\/[a-f0-9-]+$/);

  const detailPath = await page.evaluate(() => window.location.hash);
  assert.equal(detailPath, "#/support/" + target.slice("support:".length));
  await page.getByRole("link", { name: "跳到主要內容", exact: true }).focus();
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => document.activeElement?.id === "main");
  assert.equal(await page.evaluate(() => window.location.hash), detailPath);
  await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
  await page.waitForURL(/#\/work$/);
  await page.waitForFunction(({ target, previousScroll }) => (
    document.activeElement?.id === target && Math.abs(window.scrollY - previousScroll) <= 2
  ), { target, previousScroll });
  assert.equal(await filter.inputValue(), "completed");
  await page.screenshot({ path: path.join(evidence, "restored-workbench.png") });

  // Hold the real work-items GET until the user has acted on the loading view.
  for (const key of ["Shift+Tab", "PageDown"]) {
    await opener.focus();
    const savedY = await page.evaluate(() => window.scrollY);
    assert.ok(savedY > 500);
    await page.keyboard.press("Enter");
    await page.waitForURL(detailPathUrl => detailPathUrl.hash === detailPath);
    const release = Promise.withResolvers();
    await page.route("**/api/v1/work-items", async route => {
      await release.promise;
      await route.continue();
    }, { times: 1 });
    let position;
    try {
      const pending = page.waitForRequest("**/api/v1/work-items");
      await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
      await pending;
      await page.locator(".worklist-state[aria-busy=true]").waitFor();
      await page.keyboard.press(key);
      if (key === "Shift+Tab") await page.locator(".sidebar a:focus").waitFor();
      await delay(250); // Let native keyboard scrolling settle while the response is held.
      position = await page.evaluateHandle(() => ({ focus: document.activeElement, y: window.scrollY }));
      assert.ok(await position.evaluate(({ y }, saved) => Math.abs(y - saved) > 100, savedY));
    } finally {
      release.resolve();
    }
    await row.waitFor();
    await delay(150); // Include deferred restoration after the ready render.
    assert.equal(await filter.inputValue(), "completed");
    assert.ok(await position.evaluate(({ focus, y }) =>
      document.activeElement === focus && Math.abs(window.scrollY - y) <= 2), key);
    await position.dispose();
    await page.screenshot({ path: path.join(evidence, "workbench-" + key + ".png") });
  }

  await page.goto(origin + "/admin/?as=delivery-operator#/work");
  await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("unknown_external_result");
  const unknown = page.getByRole("article").filter({ hasText: "確認訊號交付結果" });
  await unknown.waitFor();
  assert.match(await unknown.innerText(), /查詢原交付/);
  const deliveryRowId = await unknown.getAttribute("id");
  assert.ok(deliveryRowId?.startsWith("delivery:"));
  await unknown.getByRole("button", { name: "開啟工作" }).click();
  await page.waitForURL(url => url.hash === "#/deliveries?delivery=" + deliveryRowId.slice("delivery:".length));
  await page.screenshot({ path: path.join(evidence, "original-delivery.png") });

  await page.goto(origin + "/admin/?as=member-a#/work");
  await page.getByRole("heading", { name: "沒有工作台權限", exact: true }).waitFor();
  assert.deepEqual(errors, []);
  console.log("Workbench verified at 1440×900:", evidence);
} finally {
  await browser?.close();
  server.kill();
}