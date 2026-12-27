// S01.1 and S01.2 in Chrome at 1440x900, zh-TW, from the built App against the composed application.
// Run npm run build first. All data are synthetic and nothing leaves the page.
// Set PROFILE_SCREENSHOTS to a directory to keep the images.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { createInterface } from "node:readline";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dist = new URL("../dist/", import.meta.url);
const path = name => fileURLToPath(new URL(name, import.meta.url));

function connect(t) {
  const bridge = spawn("python3", [path("profile_bridge.py")], {
    cwd: path("../../../"), stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: ".:apps/api/src", PYTHONDONTWRITEBYTECODE: "1", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
  });
  const replies = [];
  createInterface({ input: bridge.stdout }).on("line", line => replies.shift()?.resolve(JSON.parse(line)));
  bridge.on("exit", code => replies.splice(0).forEach(reply => reply.reject(new Error("bridge ended " + code))));
  t.after(() => { bridge.stdin.end(); });
  return message => {
    const reply = Promise.withResolvers();
    replies.push(reply);
    bridge.stdin.write(JSON.stringify(message) + "\n");
    return reply.promise;
  };
}

test("the reviewer sees every impact and reason by scrolling the drawer at 1440x900", {
  // The hosted job runs it at the candidate SHA. A development VM reports a skip, not a pass.
  skip: process.env.GITHUB_ACTIONS || process.env.PROFILE_SCREENSHOTS ? false : "needs hosted Chrome", timeout: 180_000,
}, async t => {
  const ask = connect(t);
  const website = async (act, args = [], named = {}) => (await ask({ act, args, named })).body;
  const { chromium } = await import("playwright");
  const browser = await chromium.launch({ headless: true, channel: "chrome" });
  t.after(() => browser.close());
  const failures = [];
  const open = async (actor, hash) => {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
    page.on("pageerror", error => failures.push(String(error)));
    await page.route("**/*", async route => {
      const request = route.request();
      const { pathname, search } = new URL(request.url());
      if (pathname === "/admin/") return route.fulfill({ contentType: "text/html", body: readFileSync(new URL("index.html", dist), "utf8") });
      if (pathname.startsWith("/admin/")) return route.fulfill({ path: fileURLToPath(new URL(pathname.slice("/admin/".length), dist)) });
      assert.equal(request.method(), "GET", "this check only reads");
      const reply = await ask({ method: "GET", path: pathname + search, headers: request.headers() });
      return route.fulfill({ status: reply.status, json: reply.body, headers: reply.etag ? { ETag: reply.etag } : {} });
    });
    await page.goto(`https://synthetic.invalid/admin/?as=${actor}#${hash}`);
    return page;
  };
  const image = async (page, name) => {
    if (process.env.PROFILE_SCREENSHOTS) await page.screenshot({ path: join(process.env.PROFILE_SCREENSHOTS, name + ".png") });
  };

  const known = await website("submit", ["known"], { horizon: "三年" });
  const row = await website("submit", ["again"], { shares: "known", horizon: "三年" });
  const reason = "網站身分驗證完成，證件與登記姓名相符，仍請覆核人確認兩筆資料是否同一人";
  await website("merge", [row.customer, known.customer], { reason });
  const page = await open("cms-supervisor", "/customers/" + row.customer);
  await page.getByRole("button", { name: /^核對身分案/ }).first().click();
  const drawer = page.locator("dialog[open]");
  await drawer.getByText("影響清單").waitFor();
  const tables = () => drawer.locator(".m01-table-scroll").evaluateAll(items => items.map(item => [item.scrollHeight, item.clientHeight]));
  const cut = sizes => sizes.filter(([content, shown]) => content > shown + 1);

  const sizes = await tables();
  t.diagnostic("tables content/shown " + JSON.stringify(sizes));
  assert.equal(sizes.length, 2);
  assert.deepEqual(cut(sizes), [], "a table keeps its full height");
  const [height, shown, width, across] = await drawer.evaluate(item => [item.scrollHeight, item.clientHeight, item.scrollWidth, item.clientWidth]);
  t.diagnostic(`drawer ${width}x${height} shown ${across}x${shown}`);
  assert.ok(height > shown && width <= across, "only the drawer scrolls, and only down");
  await image(page, "S01.2-top");
  const checkRow = async (item, name) => {
    await item.scrollIntoViewIfNeeded();
    const box = await item.boundingBox();
    assert.ok(box && box.width > 0 && box.height > 0 && box.y >= 0 && box.y + box.height <= 900
      && box.x >= 0 && box.x + box.width <= 1440, name + " is fully visible");
    assert.equal(await item.evaluate(row => [...row.cells].every(cell =>
      cell.scrollWidth <= cell.clientWidth + 1 && cell.scrollHeight <= cell.clientHeight + 1)), true, name + " fits in its cells");
    t.diagnostic(name + " " + JSON.stringify(box));
  };
  const statement = drawer.getByRole("row").filter({ hasText: reason });
  await checkRow(statement, "判定理由");
  assert.equal(await statement.getByRole("cell").nth(2).innerText(), reason);
  await image(page, "S01.2-reason");
  for (const name of ["客戶", "契約", "款項", "權益", "申辦", "授權"]) {
    await checkRow(drawer.getByRole("row", { name: new RegExp("^" + name + " ") }), name);
  }
  await drawer.getByRole("button", { name: "送出身分判定" }).scrollIntoViewIfNeeded();
  await image(page, "S01.2-end");
  // The cause. With automatic rows the same content is cut to fit the screen.
  await page.addStyleTag({ content: ".m01-drawer[open] { grid-auto-rows: auto !important; }" });
  const former = await tables();
  t.diagnostic("automatic rows content/shown " + JSON.stringify(former));
  assert.ok(cut(former).length > 0, "automatic rows cut the tables");

  const receipt = await open("cms-operator", `/customers/${known.customer}?registration=${known.rid}&version=${known.version}`);
  const box = name => receipt.getByRole("button", { name, exact: true }).boundingBox();
  await receipt.getByRole("button", { name: "開始核對", exact: true }).waitFor();
  const [first, second] = [await box("提出更正要求"), await box("開始核對")];
  await image(receipt, "S01.1");
  assert.ok(second.y >= first.y + first.height + 8, "the two actions do not touch");
  assert.deepEqual(failures, []);
});
