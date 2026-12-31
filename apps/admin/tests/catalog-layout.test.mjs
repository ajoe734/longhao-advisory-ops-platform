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
  let loseRevisionReceipt = false;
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
    if (loseRevisionReceipt && url.pathname.endsWith("/description-revisions") && response.ok) {
      loseRevisionReceipt = false;
      return route.abort("failed");
    }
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
  await page.getByText("1/14 已載入・本機降級模式", { exact: true }).waitFor();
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
  assert.equal(await review.locator("form,input,select,textarea").count(), 0);
  assert.deepEqual(await review.getByRole("button").allInnerTexts(), ["取消"]);
  await capture("S02.2-denied", review);
  await click(review, "取消");
  await click(details, "查看上架審查");
  await read(review, "只顯示審查摘要");
  assert.deepEqual(await review.getByRole("button").allInnerTexts(), ["取消"]);
  assert.equal(server.posts("/reviews").length, 1);

  const risk = row("model-b", 2);
  assert.equal(await button(risk, "評估暫停影響").count(), 0);
  await click(risk, "核對詳情");
  await read(details, "最新核定版 v1");
  assert.ok(await button(details, "評估暫停影響").isDisabled());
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
  await click(details, "查看上架審查");
  await read(review, "同步未知");
  await read(review, "結果未知，對外目錄尚無回執");
  await capture("S02.2-sync-unknown", review);
  const reviewsBeforeReceipt = server.posts("/reviews").length;
  assert.deepEqual(await server.run("result = public()"), []);
  await server.run('h.sync.result = "accepted"');
  await click(review, "查原目錄同步");
  await read(review, "對外目錄已接收；會員可見");
  await capture("S02.2-sync-confirmed", review);
  await read(details, "對外目錄已接收；會員可見");
  assert.equal(server.posts("/sync-checks").length, 2);
  assert.equal(server.posts("/reviews").length, reviewsBeforeReceipt);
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

  // Revisit the synced model from A. Copies share a snapshot version and are listed newest first.
  const revision = panel("revision");
  const latest = version => row("model-a", version).first();
  async function stopAdvice(version) {
    await open("product");
    await click(latest(version), "評估暫停影響");
    await read(review, id(6));
    await field(review, "new_subscriptions").selectOption("pause");
    await field(review, "existing_services").selectOption("stop_new_advice");
    await field(review, "contract_basis_ref").fill("synthetic://basis");
    await field(review, "notification_plan_ref").fill("synthetic://notice");
    await field(review, "follow_up_owner").fill("合成主管");
    await click(review, "確認限制範圍");
    await read(latest(version), "已暫停");
  }
  async function toCompliance(target, copy) {
    await click(target, "核對詳情");
    await click(details, "建立說明新版");
    await field(revision, "version").fill(copy);
    await field(revision, "text").fill("合成說明修字 " + copy);
    await click(revision, "存成新版草稿");
    await read(details, copy);
    await decide(target, "送出上架審查", "待研究核對");
    await open("research");
    await decide(target, "研究核對完成", "待法遵核准");
    await open("compliance");
    await read(target, "待法遵核准");
  }

  await server.run('links("model-a", ("active_service", 6), ("contract_terminated", 7))');
  await stopAdvice(1);
  await server.run(`bad = cases._snapshot("model-a", source_version=2)
del bad["display_rights"]
assert h.ingest(bad).status_code == 202
h.sync.result = None`);
  await click(page.locator(".catalog-header"), "重新載入");
  await read(row("model-a", 2), "missing_display_rights");
  await toCompliance(latest(1), "quarantined-copy");
  assert.equal(await button(latest(1), "核定此版本").count(), 0);
  await click(latest(1), "核對詳情");
  await read(details, "展示權利依據缺漏");
  await capture("S02.1-quarantined", details);
  await click(details, "查看上架審查");
  await read(review, "未補證前不能核定或恢復服務");
  assert.equal(await button(review, "選擇核定此版本").count(), 0);
  assert.equal(await button(review, "選擇退回修正").count(), 1);
  await capture("S02.2-quarantined", review);
  assert.deepEqual(await server.run("result = public()"), []);

  await server.run('source("model-a", 3)');
  await open("product");
  await decide(latest(3), "送出上架審查", "待研究核對");
  await open("research");
  await decide(latest(3), "研究核對完成", "待法遵核准");
  await open("compliance");
  await click(latest(3), "核定此版本");
  await field(review, "resume_existing").selectOption("resume_verified");
  await field(review, "service:" + id(6)).selectOption("resume");
  await click(review, "確認核定此版本");
  await read(latest(3), "已核准上架");
  await click(latest(3), "核對詳情");
  await click(details, "查原目錄同步");
  await read(details, "結果未知，對外目錄尚無回執");
  assert.deepEqual(await server.run("result = public()"), []);
  const filters = page.getByRole("search", { name: "型錄篩選" });
  const view = filters.getByRole("combobox").first();
  await view.selectOption("open");
  await read(filters, "共 0 筆符合");
  await capture("S02.1-open-unknown", filters);
  await view.selectOption("all");
  await server.run('h.sync.result = "accepted"');
  await click(details, "查原目錄同步");
  await read(details, "對外目錄已接收；會員可見");
  await capture("S02.1-repaired", details);
  assert.deepEqual(await server.run("result = public()"), [["model-a", 3, "description-v3"]]);
  await view.selectOption("open");
  await read(filters, "共 1 筆符合");
  await row("model-a", 3).waitFor();
  await capture("S02.1-open-confirmed", filters);
  for (const restricted of ["paused", "existing"]) {
    await view.selectOption(restricted);
    await read(filters, "共 0 筆符合");
  }
  await view.selectOption("all");
  await read(row("model-a", 1).filter({ hasText: "已暫停" }), "已暫停");

  await stopAdvice(3);
  for (const round of [1, 2]) {
    if (round === 2) await open("product");
    await toCompliance(latest(3), "correction-" + round);
    await click(latest(3), "核定此版本");
    await read(review, "既有服務：停止特定新建議；後續責任人 合成主管");
    if (round === 1) await field(review, "resume_existing").waitFor();
    await capture("S02.2-copy-" + round, review);
    await click(review, "確認核定此版本");
    await read(latest(3), "已核准上架");
    await click(latest(3), "核對詳情");
    await read(details, "既有服務：停止特定新建議；後續責任人 合成主管");
    await capture("S02.1-copy-" + round, details);
  }
  const reopened = await server.run('result = [p for p in payloads("portfolio.catalog_resumed") if p["portfolio_ref"] == "model-a"]');
  assert.deepEqual(reopened.map(p => [p.resume_scope.existing_services, p.resumed_service_refs]),
    [["resume_verified", [id(6)]], ["keep_paused", []]]);

  // All contracts end during the pause. A scheduled release must not reopen any contract.
  await stopAdvice(3);
  await server.run('links("model-a", ("member_unsubscribed", 6), ("contract_terminated", 7))');
  await toCompliance(latest(3), "release-ended");
  await click(latest(3), "核定此版本");
  await read(review, "既有服務 0 件");
  await field(review, "resume_existing").selectOption("resume_verified");
  assert.equal(await review.locator('[name^="service:"]').count(), 0);
  const start = "2099-01-02T09:11";
  await field(review, "effective_at").fill(start);
  await capture("S02.2-no-active-services", review);
  await click(review, "確認核定此版本");
  await read(latest(3), "尚未生效");
  const release = await server.run('result = payloads("portfolio.catalog_resumed")[-1]');
  assert.equal(release.resume_scope.existing_services, "resume_verified");
  assert.deepEqual(release.resumed_service_refs, []);
  assert.deepEqual(release.non_resumable_services.map(s => s.service_ref), [id(6), id(7)]);
  assert.equal(Date.parse(release.effective_at), Date.parse(start + "+08:00"));

  await open("product");
  await toCompliance(latest(3), "scheduled-copy");
  await click(latest(3), "核定此版本");
  const sent = server.posts("/reviews").length;
  await click(review, "確認核定此版本");
  await read(review, "不得早於前一版的生效時間");
  assert.equal(server.posts("/reviews").length, sent);
  await capture("S02.2-scheduled-correction", review);
  await field(review, "effective_at").fill(start);
  await click(review, "確認核定此版本");
  await read(latest(3), "尚未生效");
  await click(latest(3), "核對詳情");
  await read(details, "既有服務：停止特定新建議；後續責任人 合成主管");
  // Returning a scheduled version stops it now and keeps the original time floor.
  await open("supervisor");
  await click(latest(3), "退回修正");
  await field(review, "note").fill("補正說明文字");
  await click(review, "確認退回修正");
  await read(latest(3), "已退修");
  await open("product");
  await toCompliance(latest(3), "returned-schedule-copy");
  await click(latest(3), "核定此版本");
  await read(review, "最早為");
  const beforeEarly = server.posts("/reviews").length;
  await click(review, "確認核定此版本");
  await read(review, "不得早於前一版的生效時間");
  assert.equal(server.posts("/reviews").length, beforeEarly);
  await capture("S02.2-returned-schedule", review);

  // A pause after research invalidates the waiting copy on model B.
  await open("product");
  const draft = risk.first();
  await toCompliance(draft, "pre-pause-copy");
  await open("supervisor");
  const prior = risk.nth(1);
  await click(prior, "評估暫停影響");
  await read(review, id(1));
  await field(review, "new_subscriptions").selectOption("pause");
  await field(review, "existing_services").selectOption("manual_review");
  await click(review, "確認限制範圍");
  await read(prior, "已暫停");
  await open("compliance");
  await click(draft, "核對詳情");
  await read(details, "暫停後須重新核對");
  await capture("S02.1-recheck", details);
  await click(details, "查看上架審查");
  await read(review, "暫停後須由研究主管重新核對");
  assert.equal(await button(draft, "核定此版本").count(), 0);
  assert.equal(await button(review, "選擇核定此版本").count(), 0);
  assert.equal(await button(review, "選擇退回修正").count(), 1);
  await capture("S02.2-recheck", review);
  await open("research");
  await click(draft, "研究核對完成");
  await click(review, "確認研究核對完成");
  await button(draft, "研究核對完成").waitFor({ state: "hidden" });
  await open("compliance");
  await click(draft, "核定此版本");
  await field(review, "resume_existing").waitFor();
  await click(review, "確認核定此版本");
  await read(draft, "已核准上架");
  assert.deepEqual(await server.run('result = payloads("portfolio.catalog_reassessment_required")'), handoffs);
  // #755: leave on an actual row click, retain only edits and compare before reusing.
  await server.run('h.accept(approved("model-d"))\nh.accept(approved("model-e"))');
  const leave = async (target, keep) => {
    const dialog = page.waitForEvent("dialog").then(async question => {
      const message = question.message();
      if (keep) await question.accept();
      else await question.dismiss();
      assert.match(message, /保留草稿/);
    });
    await Promise.all([dialog, click(target, "核對詳情")]);
  };
  const edit = async target => {
    await click(target, "核對詳情");
    await click(details, "建立說明新版");
  };
  const base = row("model-d"), other = row("model-e"), next = row("model-d", 2);
  await open("product");
  await edit(base);
  await field(revision, "risk_disclosure_version").fill("risk-D");
  await leave(other, true);
  await edit(base);
  assert.equal(await field(revision, "risk_disclosure_version").inputValue(), "risk-D");
  await field(revision, "version").fill("copy-D");
  await field(revision, "text").fill("保留第一版的說明");
  await field(revision, "reason_code").fill("update_D");
  await leave(other, true);
  await server.run('source("model-d", 2, risk_level="high", risk_disclosure_version="risk-D2", description_text="高風險新版")');
  await click(page.locator(".catalog-header"), "重新載入");
  await edit(next);
  assert.equal(await field(revision, "text").inputValue(), "高風險新版");
  assert.equal(await button(revision, "採用已比較的草稿欄位").count(), 0);
  await revision.getByRole("button", { name: /^比較草稿/ }).click();
  await read(revision, "保留草稿與目前內容");
  await capture("S02.1-draft-compare", revision);
  await click(revision, "採用已比較的草稿欄位");
  assert.equal(await field(revision, "text").inputValue(), "保留第一版的說明");
  await leave(other, false);
  await edit(next);
  assert.equal(await field(revision, "text").inputValue(), "高風險新版");
  await edit(base);
  assert.equal(await field(revision, "version").inputValue(), "copy-D");
  await capture("S02.1-draft-restored", revision);
  await leave(other, true);
  // Only the latest usable source can accept a new description.
  await edit(next);
  await revision.getByRole("button", { name: /^比較草稿/ }).click();
  await click(revision, "採用已比較的草稿欄位");
  loseRevisionReceipt = true;
  await click(revision, "存成新版草稿");
  const unknown = page.locator(".catalog-unconfirmed");
  await click(unknown, "查詢原筆");
  await read(unknown, "原請求可能仍在處理");
  await capture("S02.1-draft-unknown", unknown);
  await click(unknown, "以原鍵重送");
  await unknown.waitFor({ state: "hidden" });
  await next.nth(1).waitFor();
  const [lost, replay] = server.posts("/description-revisions").slice(-2);
  assert.equal(lost.headers["idempotency-key"], replay.headers["idempotency-key"]);
  assert.equal(lost.body, replay.body);
  await edit(next.last());
  assert.equal(await field(revision, "version").inputValue(), "");
  await open("supervisor");
  await click(other, "評估暫停影響");
  await field(review, "note").fill("暫停新訂閱，既有服務續行");
  await field(review, "new_subscriptions").selectOption("stop");
  await field(review, "existing_services").selectOption("keep_active");
  await leave(base, true);
  await click(other, "評估暫停影響");
  await read(review, "已保留本版草稿");
  await button(review, "重新查證服務影響").waitFor();
  assert.equal(await field(review, "existing_services").inputValue(), "keep_active");
  await capture("S02.2-pause-restored", review);
  assert.deepEqual(failures, []);
});
