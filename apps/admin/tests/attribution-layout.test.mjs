// S12.1 to S12.4 at 1440x900 in hosted Chrome: the built App and the same in-process API as attribution.test.mjs.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { backend } from "./opportunity-host.mjs";

const images = process.env.ATTRIBUTION_SCREENSHOTS;
const origin = "https://attribution.invalid";
const dist = new URL("../dist/", import.meta.url);
const viewport = { width: 1440, height: 900 };

test("S12.1-4 zh-TW layout, refusal and recovery of an unanswered claim", {
  skip: process.env.GITHUB_ACTIONS || images ? false : "requires hosted Chrome",
  timeout: 300_000,
}, async t => {
  const { chromium } = await import("playwright");
  const sha = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
  if (process.env.UX5_SHA) assert.equal(sha, process.env.UX5_SHA);
  const browser = await chromium.launch({ channel: "chrome" });
  t.after(() => browser.close());
  const errors = [];

  /** One synthetic world with its own page. */
  async function world() {
    const api = await backend(t, "attribution_bridge.py");
    const page = await browser.newPage({ viewport, locale: "zh-TW", timezoneId: "Asia/Taipei" });
    page.on("pageerror", error => errors.push(error.message));
    page.on("dialog", dialog => dialog.accept());
    const state = { lose: false, writes: [] };
    await page.route("**/*", async route => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname.startsWith("/admin/")) {
        return route.fulfill({ path: fileURLToPath(new URL(url.pathname.slice("/admin/".length) || "index.html", dist)) });
      }
      const headers = req.headers();
      const result = await api.http({ method: req.method(), path: url.pathname + url.search, headers, body: req.postData() });
      if (req.method() === "POST") {
        state.writes.push({ key: headers["idempotency-key"], status: result.status });
        // Only the response is lost. The command already ran on the server.
        if (state.lose) { state.lose = false; return route.abort("connectionfailed"); }
      }
      return route.fulfill({ status: result.status, json: result.body, headers: result.etag ? { ETag: result.etag } : {} });
    });
    return { api, page, state, open: (actor, path) => page.goto(`${origin}/admin/?as=${actor}#${path}`),
      region: name => page.locator(`[aria-label="${name}"]`), button: name => page.getByRole("button", { name, exact: true }) };
  }
  async function capture(page, label, target) {
    await target.first().scrollIntoViewIfNeeded();
    await page.evaluate(() => document.fonts.ready.then(() => true));
    const sizes = await page.evaluate(() => [document.documentElement, document.querySelector(".screen")].map(node => [node.scrollWidth, node.clientWidth]));
    const png = await page.screenshot({ path: images ? join(images, sha, label + ".png") : undefined });
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [1440, 900]);
    t.diagnostic(JSON.stringify({ sha, label, viewport, locale: "zh-TW", sizes, pngSha256: createHash("sha256").update(png).digest("hex") }));
    for (const [width, available] of sizes) assert.ok(width <= available + 1, label);
  }

  const list = await world();
  await list.open("sales-supervisor", "/crm/worklists");
  await list.button("預覽可分派名單").click();
  await capture(list.page, "S12.1-preview", list.region("承辦容量與分層"));
  await list.button("產生名單並公平分派").click();
  await list.page.getByText(/已處理 6 筆，分派 6 筆/).first().waitFor();
  await list.api.control("leave", "sales");
  await list.open("sales-supervisor", "/crm/worklists");
  await list.page.reload();
  await capture(list.page, "S12.1-transfer", list.page.getByText(/轉交中：3 筆/));
  await list.api.control("later", 8);
  await list.open("sales-supervisor", "/crm/funnel");
  await capture(list.page, "S12.3-mature", list.region("整批結果分布"));

  const sale = await world();
  const deal = await sale.api.control("deal", false);
  await sale.open(deal.seller, deal.path);
  const claim = sale.region("提交歸因");
  await claim.locator('input[type="checkbox"]').first().check();
  await capture(sale.page, "S12.2-claim", claim);
  sale.state.lose = true;
  await claim.getByRole("button", { name: "提交歸因" }).click();
  await capture(sale.page, "S12.2-unknown", sale.page.getByText("結果未知"));
  await sale.button("查詢原筆").click();
  await sale.page.getByText("已查回原操作結果。").waitFor();
  assert.equal(new Set(sale.state.writes.map(row => row.key)).size, 1);
  await sale.open(deal.other, deal.path);
  await sale.page.reload();
  await capture(sale.page, "S12.2-denied", sale.page.getByText(/此資源超出你的授權範圍/));

  const company = await world();
  await company.api.control("pool");
  await company.open("sales", "/ownership/pool");
  await capture(company.page, "S12.4-views", company.region("公司名單視圖"));
  await company.button("受限待處理 1").click();
  await capture(company.page, "S12.4-held", company.page.getByText("受限（不可促銷）"));
  assert.deepEqual(errors, []);
});
