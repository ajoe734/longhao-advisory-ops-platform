// S17.1 to S17.3 in Chrome at 1440x900 and 1280x800, zh-TW, from the built App.
// Run npm run build first. All answers are synthetic and nothing leaves the page.
// Set AML_SCREENSHOTS to a directory to keep the images.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { CASE, CONDITION, DECLINED_TEXT, HIT, IDENTITY, answer, identities, uid } from "./aml-fixture.mjs";

const dist = new URL("../dist/", import.meta.url);

for (const [width, height] of [[1440, 900], [1280, 800]]) {
  test(`AML exception, disposition and filing screens fit and work by keyboard at ${width}x${height}`, {
    // The hosted job runs it at the candidate SHA. A development VM reports a skip, not a pass.
    skip: process.env.GITHUB_ACTIONS || process.env.AML_SCREENSHOTS ? false : "needs hosted Chrome", timeout: 180_000,
  }, async (t) => {
    const { chromium } = await import("playwright");
    const browser = await chromium.launch({ headless: true, channel: "chrome" });
    t.after(() => browser.close());

    async function open(role, hash) {
      const context = await browser.newContext({ viewport: { width, height }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
      const page = await context.newPage();
      const posts = [], gets = [], failures = [];
      page.on("pageerror", error => failures.push(String(error)));
      await page.route("**/*", route => {
        const request = route.request();
        const { pathname, searchParams } = new URL(request.url());
        if (pathname === "/admin/") return route.fulfill({ contentType: "text/html", body: readFileSync(new URL("index.html", dist), "utf8") });
        if (pathname.startsWith("/admin/")) return route.fulfill({ path: fileURLToPath(new URL(pathname.slice("/admin/".length), dist)) });
        if (pathname === "/health/ready") return route.fulfill({ json: { status: "ready", modules: [{ module_id: "M04", status: "loaded" }] } });
        if (pathname === "/internal/platform/dev-identities") return route.fulfill({ json: { items: identities } });
        if (request.method() === "POST") {
          posts.push(request.postDataJSON());
          return route.fulfill({ status: 503, json: { code: "upstream_unknown", detail: "合成中斷", correlation_id: uid(991), retryable: true } });
        }
        gets.push(pathname);
        const { status, body, version } = answer(role, pathname.replace("/api/v1", ""), searchParams);
        return route.fulfill({ status, json: body, headers: version ? { ETag: `"${version}"` } : {} });
      });
      await page.goto(`https://synthetic.invalid/admin/?as=${role}#${hash}`);
      const main = page.locator("#main");
      const check = async name => {
        const size = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
        t.diagnostic(`${name} ${width}x${height} page ${size.join("/")}`);
        assert.ok(size[0] <= size[1], `${name} must not scroll the page sideways: ${size}`);
        assert.deepEqual(failures, []);
        if (process.env.AML_SCREENSHOTS) {
          await page.screenshot({ path: join(process.env.AML_SCREENSHOTS, `${name}-${width}.png`), fullPage: true });
        }
      };
      // The context column stands beside the work at 1440 and below it at 1280.
      const columns = async layout => {
        const [left, middle, right] = await main.locator(layout).locator(":scope > *").evaluateAll(nodes =>
          nodes.map(node => { const { x, y, right: end, bottom } = node.getBoundingClientRect(); return { x, y, end, bottom }; }));
        assert.ok(left.end <= middle.x);
        assert.ok(width >= 1440 ? middle.end <= right.x : right.y >= middle.bottom, JSON.stringify([left, middle, right]));
      };
      return { page, main, posts, gets, check, columns };
    }

    const officer = await open("aml-officer", "/aml/cases");
    await officer.main.getByText("全部受限案件・共 8 筆").waitFor();
    await officer.check("S17.1-queue");
    await officer.main.getByRole("button", { name: "未完成檢核" }).press("Enter");
    await officer.main.getByText("供應商中斷，檢核未完成").waitFor();
    await officer.check("S17.1-unfinished");
    await officer.main.getByRole("button", { name: "例外案件" }).press("Enter");
    await officer.main.getByRole("button", { name: CASE.match }).press("Enter");
    await officer.main.getByText(IDENTITY).first().waitFor();
    await officer.main.getByText(HIT).first().waitFor();
    await officer.columns(".m04-case-layout");
    const [verified, candidate] = await officer.main.locator(".m04-compared").evaluateAll(nodes =>
      nodes.map(node => { const { x, y, right } = node.getBoundingClientRect(); return { x, y, right }; }));
    assert.ok(verified.right <= candidate.x && Math.abs(verified.y - candidate.y) < 2, "the two sources stand side by side");
    await officer.check("S17.1-comparison");

    // Keyboard only: recommend, lose the answer, and find the original instead of a second command.
    await officer.main.getByLabel("調查動作").selectOption("escalate");
    await officer.main.getByLabel("調查或處置理由").fill("synthetic_birth_year_differs");
    await officer.main.getByLabel("建議處置").selectOption("exclude_match");
    await officer.main.locator(`.m04-evidence-selection input[value="${uid(702)}"]`).press("Space");
    await officer.main.getByRole("button", { name: "送出調查作業" }).press("Enter");
    await officer.main.getByText("原請求待查，結果尚未確認").waitFor();
    assert.equal(await officer.main.getByRole("button", { name: "重送原請求" }).count(), 0);
    assert.equal(officer.posts.length, 1);
    await officer.check("S17.1-unknown");

    const edd = await open("aml-officer", `/aml/cases/${CASE.returned}`);
    await edd.main.getByText("退回補正").first().waitFor();
    await edd.columns(".m04-case-layout");
    await edd.check("S17.2-returned");

    const supervisor = await open("aml-supervisor", `/aml/cases/${CASE.escalated}`);
    await supervisor.main.getByText("無法完成審查，結論尚未成立").waitFor();
    assert.ok(await supervisor.main.getByRole("button", { name: "核定限制" }).isDisabled());
    await supervisor.check("S17.2-decision");

    const filing = await open("aml-officer", "/aml/cases");
    await filing.main.getByRole("button", { name: "受限申報" }).press("Enter");
    await filing.main.getByRole("button", { name: CASE.restricted }).press("Enter");
    await filing.main.getByText("第 1 版・等待外部結果").first().waitFor();
    await filing.columns(".m04-filing-layout");
    await filing.check("S17.3-waiting");

    const judge = await open("aml-supervisor", "/aml/cases");
    await judge.main.getByRole("button", { name: "受限申報" }).press("Enter");
    await judge.main.getByRole("button", { name: CASE.undecided }).press("Enter");
    await judge.main.getByLabel("不申報的理由").fill(DECLINED_TEXT);
    await judge.main.locator(`.m04-evidence-selection input[value="${uid(700)}"]`).press("Space");
    assert.ok(await judge.main.getByRole("button", { name: "決定不申報" }).isEnabled());
    await judge.columns(".m04-filing-layout");
    await judge.check("S17.3-judgement");

    const sales = await open("sales", `/aml/cases/${CASE.restricted}`);
    await sales.main.getByRole("heading").first().waitFor();
    await sales.page.waitForLoadState("networkidle");
    assert.ok(!(await sales.main.innerText()).includes(CONDITION));
    await sales.page.goto("https://synthetic.invalid/admin/?as=sales#/aml/cases");
    await sales.main.getByText("申請檢核狀態").waitFor();
    await sales.main.getByText(uid(204)).waitFor();
    assert.ok(!sales.gets.some(path => /\/aml\/(screenings|filings)|\/aml\/cases$/.test(path)));
    await sales.check("S17.1-neutral");
  });
}
