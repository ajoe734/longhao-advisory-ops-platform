import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

export function checkAdoption(headers, body, version) {
  assert.equal(headers["if-match"], '"' + version + '"');
  assert.ok(headers["idempotency-key"]?.trim());
  assert.deepEqual(body, { adoption: "adopted", executed_at: null });
}

async function main(origin, folder) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
  const binding = JSON.parse(readFileSync(0, "utf8"));
  const { contract, decision, snapshot, version } = binding;
  const base = origin + "/api/v1/member-portfolio-workspaces/" + contract;
  const target = base + "/decisions/" + decision;
  for (let i = 0; i < 60; i++) {
    const status = await fetch(origin + "/health/ready", { redirect: "error", signal: AbortSignal.timeout(2000) })
      .then(res => res.json()).catch(() => null);
    if (status) {
      assert.equal(status.environment, "test");
      assert.equal(status.provider_mode, "synthetic");
      assert.equal(status.status, "ready");
      break;
    }
    assert.ok(i < 59, "test fixture unavailable");
    await delay(250);
  }

  const load = createRequire(new URL("../../apps/admin/package.json", import.meta.url));
  const browser = await load("playwright").chromium.launch({ channel: "chrome", args: ["--no-proxy-server"] });
  try {
    const page = await browser.newPage({ locale: "zh-TW", timezoneId: "Asia/Taipei",
      serviceWorkers: "block", viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(15000);
    const images = {}, unexpected = [], writes = [];
    page.on("pageerror", error => unexpected.push(error.name));
    await page.route("**/*", route => {
      const request = route.request();
      if (new URL(request.url()).origin !== origin) {
        unexpected.push("external request");
        return route.abort();
      }
      if (request.method() !== "GET") {
        writes.push(request.method());
        if (request.url() !== target + "/adoption-reports" || writes.length > 1) return route.abort();
      }
      return route.continue();
    });
    const panel = page.getByRole("region", { name: "會員專屬 Portfolio", exact: true });
    const button = name => panel.getByRole("button", { name, exact: true });
    const identity = page.locator(".identity select");
    async function shot(name, locator) {
      await locator.waitFor();
      await locator.evaluate(el => el.scrollIntoView({ block: "center" }));
      const bytes = await page.screenshot({ path: join(folder, name + ".png"), mask: [page.locator(".identity")] });
      images[name] = createHash("sha256").update(bytes).digest("hex");
    }
    async function open() {
      await button(contract).click();
      await panel.getByRole("heading", { name: "契約 " + contract, exact: true }).waitFor();
      assert.equal(await identity.inputValue(), "member-a");
    }
    await page.goto(origin + "/admin/?as=member-a#/entitlements");
    await open();
    await shot("S09.1", panel.getByText("專屬投組可使用・工作區版本 " + version, { exact: true }));
    await button("檢視啟用條件").click();
    await shot("S09.2", panel.getByRole("heading", { name: "專屬服務啟用與授權變更抽屜" }));
    await button("關閉啟用條件抽屜").click();
    const card = panel.locator(".member-decision").filter({ hasText: decision });
    await card.getByLabel("交付分階回執").waitFor();
    const [response] = await Promise.all([
      page.waitForResponse(target + "/adoption-reports"), button("送出本人回報").click(),
    ]);
    assert.ok(response.ok());
    checkAdoption(await response.request().allHeaders(), response.request().postDataJSON(), version);
    await card.getByText(/^已採納・/).waitFor();
    const [outcome] = await Promise.all([
      page.waitForResponse(target + "/execution-outcome"), button("檢視實績證據・決策 " + decision).click(),
    ]);
    assert.equal(outcome.status(), 200);
    const result = await outcome.json();
    assert.equal(result.decision_id, decision);
    assert.equal(result.adoption_status, "adopted");
    assert.equal(result.execution_status, "unknown");
    assert.equal(result.unavailable, "access_denied");
    assert.equal(result.verified_execution, null);
    assert.equal(result.member_return_bps, null);
    await card.getByText("已採納・執行狀態未知", { exact: true }).waitFor();
    await shot("S10.2", card.getByText("沒有權限查閱此成交證據", { exact: true }));
    await identity.selectOption("member-b");
    await shot("denied", panel.getByText("目前沒有可檢視的親帶契約。"));
    for (const id of [contract, decision, snapshot]) assert.ok(!(await panel.innerText()).includes(id));
    await identity.selectOption("member-a");
    await open();
    await shot("recovered", card.getByText(/^已採納・/));
    await page.goto(origin + "/admin/?as=analyst#/research/candidates/decision-inbox?case=" + binding.case);
    await page.getByText("會員資料快照", { exact: true }).waitFor();
    assert.equal(await identity.inputValue(), "analyst");
    await shot("S10.1", page.locator("dd").filter({ hasText: snapshot }));
    assert.deepEqual(unexpected, []);
    assert.deepEqual(writes, ["POST"]);
    writeFileSync(join(folder, "receipt.json"), JSON.stringify({ binding, images, writes }, null, 2));
  } finally {
    await browser.close();
  }
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) await main(...process.argv.slice(2));
