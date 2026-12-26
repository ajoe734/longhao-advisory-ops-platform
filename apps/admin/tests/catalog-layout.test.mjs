// Built /catalog, real M05 HTTP handlers via TestClient, synthetic identities and providers.
// No listening socket. Run in hosted Chrome or set CATALOG_SCREENSHOTS on the acceptance host.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const images = process.env.CATALOG_SCREENSHOTS;
const dist = new URL("../dist/", import.meta.url);
const origin = "https://catalog.invalid";
const viewport = { width: 1440, height: 900 };
const id = n => "00000000-0000-0000-0000-" + String(n).padStart(12, "0");

test("S02.1 / S02.2 at 1440×900 zh-TW — approval, risk reassessment and scoped recovery", {
  skip: process.env.GITHUB_ACTIONS || images ? false : "needs hosted Chrome or Windows acceptance",
  timeout: 180_000,
}, async t => {
  const { chromium } = await import("playwright");
  const { backend } = await import("./catalog-host.mjs");
  const server = await backend(t);
  await server.run(`source("model-a")
approved("model-b")
source("model-b", 2, risk_level="high", risk_disclosure_version="risk-disclosure-v2")
links("model-b", ("active_service", 1), ("pending_signature", 2))
approved("model-c")
links("model-c", ("active_service", 3), ("contract_terminated", 4), ("pending_delivery", 5))`);

  const browser = await chromium.launch({ channel: "chrome" });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport, locale: "zh-TW", timezoneId: "Asia/Taipei" });
  const sha = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
  const failures = [];
  page.on("pageerror", error => failures.push(error.message));
  await page.route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) {
      failures.push(url.origin);
      return route.abort();
    }
    if (url.pathname.startsWith("/admin/")) {
      const asset = url.pathname.slice("/admin/".length) || "index.html";
      return route.fulfill({ path: fileURLToPath(new URL(asset, dist)) });
    }
    const response = await server.fetch(url.pathname + url.search, {
      method: req.method(), headers: req.headers(), body: req.postData() ?? undefined,
    });
    if (!response.ok) failures.push([req.method(), url.pathname, response.status]);
    const headers = Object.fromEntries(response.headers);
    delete headers["content-length"];
    await route.fulfill({ status: response.status, headers, body: await response.text() });
  });

  const panel = name => page.locator(`[aria-labelledby="catalog-${name}-title"]`);
  const details = panel("details"), review = panel("review"), resume = panel("resume");
  const row = (model, version = 1) => page.locator(".catalog-workbench > .catalog-table-scroll tbody tr")
    .filter({ hasText: model }).filter({ hasText: "v" + version + "／" });
  const button = (scope, name) => scope.getByRole("button", { name, exact: true });
  const click = (scope, name) => button(scope, name).click();
  const field = (scope, name) => scope.locator(`[name="${name}"]`);
  const read = (scope, text) => scope.getByText(text).first().waitFor();
  const open = role => page.goto(`${origin}/admin/?as=${role}#/catalog`);
  async function capture(label, scope) {
    await scope.scrollIntoViewIfNeeded();
    const sizes = await page.evaluate(() => [document.documentElement, document.querySelector(".screen")]
      .map(node => [node.scrollWidth, node.clientWidth]));
    t.diagnostic(`${sha} ${label} 1440×900 zh-TW page/screen ${JSON.stringify(sizes)}`);
    for (const [width, available] of sizes) assert.ok(width <= available + 1, label);
    if (images) await page.screenshot({ path: join(images, sha, label + ".png"), fullPage: true });
  }
  async function decide(model, action, state) {
    await click(model, action);
    await click(review, "確認" + action);
    await read(model, state);
  }

  // A — after submission the same operator cannot approve. An unknown receipt only permits lookup.
  await open("product");
  const [model, source, times] = await row("model-a").evaluate(tr =>
    Array.from(tr.cells).slice(0, 3).map(cell => cell.innerText));
  assert.match(model, /^平衡模型\nbalanced · TW · model-a$/);
  assert.match(source, /^pantheon-agent-model-a\npantheon-pool-model-a · /);
  assert.match(times, /\S\n績效至 /);
  await click(row("model-a"), "核對詳情");
  await read(details, "另一投資公司的資金");
  await capture("S02.1-source", details);
  await click(details, "送出上架審查");
  await click(review, "確認送出上架審查");
  await read(review, "只顯示審查摘要");
  assert.equal(await button(review, "確認核定此版本").count(), 0);
  await capture("S02.2-denied", review);

  const risk = row("model-b", 2);
  await decide(risk, "送出上架審查", "待研究核對");
  await open("research");
  await decide(row("model-a"), "研究核對完成", "待法遵核准");
  await decide(risk, "研究核對完成", "待法遵核准");
  await open("compliance");
  await click(row("model-a"), "核定此版本");
  await read(review, "每次對客建議仍須分析師確認");
  await click(review, "確認核定此版本");
  await read(row("model-a"), "已核准上架");
  await click(row("model-a"), "核對詳情");
  await click(details, "查原目錄同步");
  await read(details, "結果未知，對外目錄尚無回執");
  await capture("S02.1-sync-unknown", details);
  await server.run('h.sync.result = "accepted"');
  await click(details, "查原目錄同步");
  await read(details, "對外目錄已接收；會員可見");
  assert.equal(server.posts("/sync-checks").length, 2);
  assert.deepEqual(await server.run("result = public()"), [["model-a", 1, "description-v1"]]);

  // B — the affected audience and the required treatment plan belong to this revision alone.
  await click(risk, "核定此版本");
  await read(review, "系統比對為重大變更");
  await read(review, id(1));
  assert.ok(!(await review.innerText()).includes(id(3)));
  await click(review, "確認核定此版本");
  await read(review, "有 4 個欄位需要修正");
  await field(review, "plan_existing").selectOption("manual_review");
  await field(review, "plan_applications").selectOption("reassess");
  await field(review, "contract_basis_ref").fill("synthetic://contract/1");
  await field(review, "notification_plan_ref").fill("synthetic://notice/1");
  await capture("S02.2-risk", review);
  await click(review, "確認核定此版本");
  await read(risk, "已核准上架");
  const handoffs = await server.run('result = payloads("portfolio.catalog_reassessment_required")');
  assert.deepEqual(handoffs.map(r => [r.affected_service_refs, r.affected_application_refs]), [[[id(1)], [id(2)]]]);

  // C — transport recovery alone cannot lift the pause or replay a stale delivery.
  const paused = row("model-c");
  await open("supervisor");
  await click(paused, "評估暫停影響");
  await read(review, "待交付建議 1 件");
  await field(review, "new_subscriptions").selectOption("pause");
  await field(review, "existing_services").selectOption("manual_review");
  await click(review, "確認限制範圍");
  await read(paused, "已暫停");
  await click(paused, "查看恢復條件");
  await read(resume, "尚未滿足恢復條件");
  assert.equal(await button(resume, "記錄風險確認").count(), 0);
  await capture("S02.2-limited", resume);
  await open("research");
  await click(paused, "查看恢復條件");
  await field(resume, "note").fill("已核對風險、時點與展示權利");
  await click(resume, "記錄風險確認");
  await details.waitFor();
  await open("supervisor");
  await click(paused, "查看恢復條件");
  await field(resume, "existing_services").selectOption("resume_verified");
  await field(resume, "service:" + id(3)).selectOption("resume");
  for (const name of ["reason_code", "evidence_ref", "source_recovery_evidence_ref", "data_freshness", "display_rights"]) {
    await field(resume, name).fill(name === "reason_code" ? "synthetic_resume" : "synthetic://" + name);
  }
  await field(resume, "source_freshness_valid_until").fill("2099-01-01T08:00");
  await click(resume, "核對恢復內容");
  await click(resume, "確認恢復訂閱");
  await read(resume, "恢復完成");
  await read(resume, id(4) + "（契約已終止）");
  await capture("S02.2-resumed", resume);
  const [result] = await server.run('result = payloads("portfolio.catalog_resumed")');
  assert.deepEqual(result.resumed_service_refs, [id(3)]);
  assert.deepEqual(result.withheld_delivery_refs, [id(5)]);
  assert.equal(result.replay_stale_signals, false);
  assert.deepEqual(failures, []);
});
