// Hosted Chrome uses the built App and the same in-process FastAPI fixture as the DOM suite.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { backend } from "./opportunity-host.mjs";

const images = process.env.OPPORTUNITY_SCREENSHOTS;
const origin = "https://opportunity.invalid";
const dist = new URL("../dist/", import.meta.url);
const viewport = { width: 1440, height: 900 };

test("S11.1–3 zh-TW scoped access and recovery of an unanswered command", {
  skip: process.env.GITHUB_ACTIONS || images ? false : "requires hosted Chrome",
  timeout: 180_000,
}, async t => {
  const { chromium } = await import("playwright");
  const sha = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
  if (process.env.UX5_SHA) assert.equal(sha, process.env.UX5_SHA);
  const api = await backend(t);
  const browser = await chromium.launch({ channel: "chrome" });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport, locale: "zh-TW", timezoneId: "Asia/Taipei" });
  const errors = [], writes = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname.startsWith("/admin/")) {
      const asset = url.pathname.slice("/admin/".length) || "index.html";
      return route.fulfill({ path: fileURLToPath(new URL(asset, dist)) });
    }
    const headers = req.headers();
    const result = await api.http({ method: req.method(), path: url.pathname + url.search, headers, body: req.postData() });
    if (req.method() === "POST" && url.pathname.endsWith("/source-case")) {
      writes.push({ key: headers["idempotency-key"], status: result.status, body: req.postData() });
      // Only the response is lost. The command already ran on the server.
      if (writes.length === 1) return route.abort("connectionfailed");
    }
    return route.fulfill({ status: result.status, json: result.body, headers: result.etag ? { ETag: result.etag } : {} });
  });
  const open = (actor, path) => page.goto(origin + "/admin/?as=" + actor + "#" + path);
  const region = name => page.locator('[aria-label="' + name + '"]');
  const button = name => page.getByRole("button", { name, exact: true });
  async function capture(label, target) {
    await target.first().scrollIntoViewIfNeeded();
    await page.evaluate(() => document.fonts.ready.then(() => true));
    const sizes = await page.evaluate(() => [document.documentElement, document.querySelector(".screen")]
      .map(node => [node.scrollWidth, node.clientWidth]));
    const png = await page.screenshot({ path: images ? join(images, sha, label + ".png") : undefined });
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [1440, 900]);
    t.diagnostic(JSON.stringify({ sha, label, viewport, locale: "zh-TW", sizes,
      pngSha256: createHash("sha256").update(png).digest("hex") }));
    for (const [width, available] of sizes) assert.ok(width <= available + 1, label);
  }

  await open("sales-supervisor", "/crm/worklists");
  await button("預覽可分派名單").click();
  await capture("S11.1", page.getByText(/可分派 6 筆、排除或暫緩 0 筆/));
  await button("產生名單並公平分派").click();
  await page.getByText(/已處理 6 筆，分派 6 筆/).first().waitFor();
  await button("建立下一版草稿").click();
  await capture("S11.3", region("來源規則與逐筆入選證據").locator('input[name="effective_from"]'));

  const cases = async actor => (await api.api(actor, "/crm/sources/S01")).body.decisions.map(row => row.opportunity_id);
  const own = await cases("sales"), all = await cases("sales-supervisor");
  assert.equal(own.length, 3);
  assert.equal(all.length, 6);
  await open("sales", "/crm/opportunities/" + all.find(id => !own.includes(id)));
  await capture("S11.2-denied", page.getByText(/此資源超出你的授權範圍/));
  assert.equal(await region("機會詳情與聯絡結果").count(), 0);

  const path = "/crm/opportunities/" + own[0];
  await open("sales", path);
  const form = region("聯絡結果");
  await form.locator("select").first().selectOption("unreachable");
  await form.getByLabel(/^下一步/).fill("明天再撥");
  await button("儲存聯絡結果").click();
  await capture("S11.2-unknown", page.getByText(/結果未知/));
  assert.ok(await button("儲存聯絡結果").isDisabled());
  await button("查詢原筆").click();
  await button("查詢原筆").waitFor({ state: "hidden" });
  await capture("S11.2-recovered", page.getByText(/明天再撥/));
  assert.equal(writes.length, 2);
  assert.ok(writes[0].key);
  assert.equal(writes[0].status, 200);
  assert.deepEqual(writes[1], writes[0]);
  const readback = await api.api("sales", path + "/source-case");
  assert.deepEqual(readback.body.contacts.map(row => row.next_step), ["明天再撥"]);
  assert.deepEqual(errors, []);
});
