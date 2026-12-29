// A loader only for the pinned layout test, and a separate suite for its missing screens.
// Resolve both Playwright and the synthetic host from the *product* checkout.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join, resolve, win32 } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const origin = "https://catalog.invalid";
const admin = resolve("apps/admin");
const viewport = { width: 1440, height: 900 };
const launchInfo = JSON.parse(process.env.CATALOG_RUN ?? "null");
const output = launchInfo && join(process.env.CATALOG_SCREENSHOTS, launchInfo.product);
const save = (name, data) => writeFileSync(join(output, name + ".json"),
  JSON.stringify({ run: launchInfo, ...data }, null, 2), { flag: "wx" });
const sha256 = data => createHash("sha256").update(data).digest("hex");
const id = n => "00000000-0000-0000-0000-" + String(n).padStart(12, "0");

export function browserInfo(channel, args, version) {
  const executable = win32.basename(args[0]).toLowerCase();
  assert.ok(["chrome", "msedge"].includes(channel));
  assert.equal(executable, channel + ".exe");
  assert.match(version, /^\d+\.\d+\.\d+\.\d+$/);
  return { executable, version, name: channel === "chrome" ? "Google Chrome" : "Microsoft Edge" };
}

function instrument(kind) {
  const { chromium } = createRequire(join(admin, "package.json"))("playwright");
  const launch = chromium.launch.bind(chromium);
  chromium.launch = async options => {
    assert.equal(options.channel, "chrome");
    const channel = launchInfo.channel;
    const browser = await launch({ ...options, channel });
    try {
      const cdp = await browser.newBrowserCDPSession();
      const result = await cdp.send("Browser.getBrowserCommandLine");
      const actual = browserInfo(channel, result.arguments, browser.version());
      await cdp.detach();
      save(kind + "-browser", { actual });
      console.log(kind, actual.name, actual.version, launchInfo.round);
      if (kind === "layout") {
        const calls = [];
        const newPage = browser.newPage.bind(browser);
        browser.newPage = async options => {
          const page = await newPage(options);
          page.on("response", response => {
            const req = response.request();
            if (new URL(req.url()).pathname.startsWith("/api/v1/catalog/")) {
              calls.push(requestEvidence(req, response.status()));
            }
          });
          return page;
        };
        browser.on("disconnected", () => {
          const originals = readdirSync(output).filter(file => file.endsWith(".png"));
          save("layout-requests", { calls, hashes: Object.fromEntries(originals.map(file =>
            [file, sha256(readFileSync(join(output, file)))])) });
        });
      }
      return browser;
    } catch (error) {
      await browser.close();
      throw error;
    }
  };
  return chromium;
}

export function requestEvidence(req, status) {
  const url = new URL(req.url());
  assert.equal(url.origin, origin);
  const headers = req.headers();
  const role = headers.authorization;
  assert.ok(["product", "research", "compliance", "supervisor", "outsider", "unscoped"].includes(role));
  return {
    method: req.method(), path: url.pathname + url.search, role, status,
    key: headers["idempotency-key"], version: headers["if-match"],
    body: req.postData() === null ? null : JSON.parse(req.postData()),
  };
}

export function assertText(text, required) {
  assert.ok(required.length);
  for (const phrase of required) assert.ok(text.includes(phrase), "missing rendered text: " + phrase);
}

export function assertDeniedActions(allowed, controls) {
  assert.deepEqual(allowed, ["request_changes", "pause"]);
  assert.deepEqual(controls.row, ["退回修正", "評估暫停影響"]);
  assert.deepEqual(controls.review, ["選擇退回修正", "選擇評估暫停影響"]);
  assert.equal(controls.approvals, 0, "unexpected approval entry or confirmation");
}

async function scenario(t, browser, name, required, run) {
  const { backend } = await import(pathToFileURL(join(admin, "tests/catalog-host.mjs")));
  const server = await backend(t);
  const page = await browser.newPage({ viewport, locale: "zh-TW", timezoneId: "Asia/Taipei" });
  t.after(() => page.close());
  page.setDefaultTimeout(10000);
  const calls = [], shots = [], errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    try {
      const req = route.request();
      const url = new URL(req.url());
      assert.equal(url.origin, origin);
      if (url.pathname.startsWith("/admin/")) {
        return await route.fulfill({ path: join(admin, "dist", url.pathname.slice(7) || "index.html") });
      }
      const response = await server.fetch(url.pathname + url.search, {
        method: req.method(), headers: req.headers(), body: req.postData() ?? undefined,
      });
      const headers = Object.fromEntries(response.headers);
      delete headers["content-length"];
      const body = await response.text();
      if (url.pathname.startsWith("/api/v1/catalog/")) {
        calls.push({ ...requestEvidence(req, response.status), response: JSON.parse(body) });
      }
      await route.fulfill({ status: response.status, headers, body });
    } catch (error) {
      errors.push(String(error));
      await route.abort();
    }
  });

  const panel = key => page.locator('[aria-labelledby="catalog-' + key + '-title"]');
  const details = panel("details"), review = panel("review"), resume = panel("resume");
  const row = (version = 1) => page.locator(".catalog-workbench > .catalog-table-scroll tbody tr")
    .filter({ hasText: "model-a" }).filter({ hasText: "v" + version + "／" }).first();
  const state = key => page.locator('[data-state="' + key + '"]');
  const button = (scope, label) => scope.getByRole("button", { name: label, exact: true });
  const click = (scope, label) => button(scope, label).click();
  const field = (scope, key) => scope.locator('[name="' + key + '"]');
  const read = (scope, phrase) => scope.getByText(phrase).first().waitFor();
  const open = role => page.goto(origin + "/admin/?as=" + role + "#/catalog");
  async function reloadSource() {
    await click(page.locator(".catalog-workbench > .catalog-header"), "重新載入");
    await row(2).waitFor();
  }
  async function decide(version, label, result) {
    await click(row(version), label);
    await click(review, "確認" + label);
    await read(row(version), result);
  }
  async function research(version = 1) {
    await open("research");
    await decide(version, "研究核對完成", "待法遵核准");
  }
  async function submit(version = 1) {
    await decide(version, "送出上架審查", "待研究核對");
    await research(version);
    await open("compliance");
  }
  async function pause() {
    await open("supervisor");
    await click(row(), "評估暫停影響");
    await read(review, "待交付建議 1 件");
    await field(review, "new_subscriptions").selectOption("pause");
    await field(review, "existing_services").selectOption("manual_review");
    await click(review, "確認限制範圍");
    await read(row(), "已暫停");
    await click(row(), "核對詳情");
  }

  async function capture(label, scope, controls) {
    const phrases = required[label];
    await read(scope, phrases[0]);
    await page.evaluate(() => document.fonts.ready);
    const focus = scope.getByText(phrases[0]).first();
    await focus.evaluate(node => node.scrollIntoView({ block: "center", behavior: "instant" }));
    const facts = await page.evaluate(() => [innerWidth, innerHeight, navigator.language]);
    assert.deepEqual(facts, [1440, 900, "zh-TW"]);
    const text = await scope.innerText();
    assertText(text, phrases);
    const box = await focus.boundingBox();
    assert.ok(box && box.y >= 0 && box.y + box.height <= 900 && box.x >= 0 && box.x + box.width <= 1440, label);
    const png = await page.screenshot({ path: join(output, label + ".png") });
    assertText(await scope.innerText(), phrases);
    shots.push({ label, phrases, text, facts, sha256: sha256(png), after: calls.length, controls });
  }

  const record = { name, calls, shots, errors, status: "failed" };
  try {
    await run({ server, page, calls, open, reloadSource, row, button, click, field, read, state, capture, decide, research, submit,
      pause, details, review, resume, revision: panel("revision") });
    assert.deepEqual(errors, []);
    assert.deepEqual(shots.map(s => s.label), Object.keys(required));
    record.status = "passed";
  } catch (error) {
    record.failure = error.stack;
    await page.screenshot({ path: join(output, name + "-failure.png") }).catch(() => {});
    throw error;
  } finally {
    save(name, record);
  }
}

const affected = 'approved()\napproved("model-b")\nlinks("model-a", ("active_service", 1), ("pending_signature", 2), ("pending_delivery", 3), ("contract_terminated", 4))\nlinks("model-b", ("active_service", 5))';
const riskier = 'source("model-a", 2, risk_level="high", risk_disclosure_version="risk-disclosure-v2")';

async function approval({ server, page, calls, open, row, click, read, button, state, capture, decide, research, review, details }) {
  await server.run("source()");
  await open("product");
  await click(row(), "核對詳情");
  await capture("pending-review", state("pending-review"));
  await decide(1, "送出上架審查", "待研究核對");
  await state("denied").waitFor();
  const submitted = calls.find(c => c.method === "POST");
  const controls = {
    row: await row().locator(".catalog-actions button").allInnerTexts(),
    review: await review.locator("form button").allInnerTexts(),
    approvals: await page.getByRole("button", { name: /核定此版本/ }).count(),
  };
  assertDeniedActions(submitted.response.allowed_actions, controls);
  assert.equal(await button(row(), "核定此版本").count(), 0);
  assert.equal(await button(review, "選擇核定此版本").count(), 0);
  assert.equal(await button(review, "確認核定此版本").count(), 0);
  await capture("denied", review, controls);
  // The notice says "summary only", yet these two actions really open. Cancel both.
  await click(review, "選擇退回修正");
  await capture("denied-return", review);
  await click(review, "取消");
  await click(details, "查看上架審查");
  await click(review, "選擇評估暫停影響");
  await capture("denied-pause", review);
  await click(review, "取消");
  assert.equal(calls.filter(c => c.method === "POST").length, 1);

  // Separate HTTP authorization check on the synthetic host, not a UI submission.
  const refusal = await page.evaluate(async ({ path, version }) => {
    const response = await fetch(path, {
      method: "POST",
      headers: { Authorization: "product", "Content-Type": "application/json",
        "If-Match": '"' + version + '"', "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ action: "compliance_approved", reason_code: "catalog_review_completed",
        evidence_ref: "synthetic://catalog/denied" }),
    });
    return [response.status, (await response.json()).code];
  }, { path: submitted.path, version: submitted.response.version });
  assert.deepEqual(refusal, [403, "forbidden"]);
  assert.deepEqual(await server.run('result = payloads("portfolio.catalog_approved")'), []);
  await research();
  await open("compliance");
  await click(row(), "核對詳情");
  await click(details, "查看上架審查");
  await capture("approvable", review);
  await click(review, "選擇核定此版本");
  await read(review, "每次對客建議仍須分析師確認");
  await click(review, "確認核定此版本");
  await read(row(), "已核准上架");
  assert.equal((await server.run('result = payloads("portfolio.catalog_approved")')).length, 1);
  await click(row(), "核對詳情");
  await click(details, "查原目錄同步");
  await read(details, "結果未知，對外目錄尚無回執");
  await click(details, "查看上架審查");
  await capture("approved-summary", review);
  await capture("sync-unknown", details);
  assert.deepEqual(await server.run("result = public()"), []);
  await server.run('h.sync.result = "accepted"');
  await click(details, "查原目錄同步");
  await capture("sync-accepted", details);
  assert.deepEqual(await server.run("result = public()"), [["model-a", 1, "description-v1"]]);
}

async function evidence({ server, open, reloadSource, row, click, button, details, state, submit, decide, capture }) {
  await server.run('source(evidence=False)');
  await open("product");
  await click(row(), "核對詳情");
  await capture("source-unverified", state("source-unverified"));
  assert.ok(await button(details, "送出上架審查").isDisabled());
  assertText(await details.innerText(), ["未驗證，禁止以實績宣稱"]);
  await server.run('source("model-a", 2)');
  await reloadSource();
  await submit(2);
  await decide(2, "核定此版本", "已核准上架");
  await capture("repaired", row(2));
  await click(row(), "核對詳情");
  await state("source-unverified").waitFor();
}

async function change({ server, page, open, reloadSource, row, click, decide, field, review, read, details, capture, button }) {
  await server.run("source()");
  await open("product");
  await decide(1, "送出上架審查", "待研究核對");
  await open("research");
  await click(row(), "研究核對完成");
  await field(review, "note").fill("已核對風險文件");
  await server.run(riskier);
  await click(review, "確認研究核對完成");
  await read(page, "catalog_source_changed");
  await click(row(), "研究核對完成");
  assert.equal(await field(review, "note").inputValue(), "已核對風險文件");
  await reloadSource();
  await click(row(), "核對詳情");
  await click(details, "查看上架審查");
  await capture("source-changed", review);
  assert.equal(await button(review, "選擇核定此版本").count(), 0);
}

async function unavailable({ server, page, open, row, click, state, details, button, capture }) {
  await server.run('approved()\nsource("model-a", 2, risk_level="high", perf_as_of="2026-12-19T08:30:00Z")');
  // Only the performance projection is unavailable, as in catalog-subflows.test.mjs.
  server.after = async (call, response) => {
    if (!call.url.pathname.endsWith("/portfolios")) return;
    const page = await response.json();
    page.items.find(item => item.snapshot_version === 2).performance_return_bps = null;
    return Response.json(page);
  };
  await open("product");
  await click(row(2), "核對詳情");
  await capture("performance-unavailable", state("performance-unavailable"));
  const reliable = await page.evaluate(() =>
    new Date("2026-12-19T08:00:00Z").toLocaleString("zh-TW", { timeZone: "Asia/Taipei" }));
  assertText(await state("performance-unavailable").innerText(), ["最後可靠時點 " + reliable]);
  assert.ok(await button(details, "送出上架審查").isDisabled());
}

async function access({ server, open, page, row, click, review, capture }) {
  await server.run(affected);
  await open("outsider");
  await capture("outsider", page.locator(".screen"));
  assert.doesNotMatch(await page.locator(".screen").innerText(), /model-a|平衡模型/);
  await open("unscoped");
  await click(row(), "評估暫停影響");
  await capture("unscoped", review);
  assert.doesNotMatch(await review.innerText(), /\d+ 件/);
}

async function revise({ server, open, row, click, read, field, decide, submit, review, details, revision, capture }, returned) {
  await server.run(returned ? "source()" : affected);
  await open("product");
  if (returned) {
    await decide(1, "送出上架審查", "待研究核對");
    await open("research");
    await click(row(), "退回修正");
    await field(review, "note").fill("第二段缺少來源依據");
    await click(review, "確認退回修正");
    await read(row(), "已退修");
    await open("product");
  }
  await click(row(), "核對詳情");
  if (returned) await capture("returned", details);
  await click(details, "建立說明新版");
  await field(revision, "version").fill("description-v1b");
  await field(revision, "text").fill("更正用字。會員自行決定是否採納。");
  await click(revision, "存成新版草稿");
  await read(details, "description-v1b");
  await capture(returned ? "revised" : "correction", details);
  await submit();
  await decide(1, "核定此版本", "已核准上架");
  await click(row(), "核對詳情");
  await capture(returned ? "reapproved" : "corrected", details);
  const rows = await server.run('result = [[r["listing_state"], r["source_refs"]] for r in h.list_staff().json()["items"] if r["portfolio_ref"] == "model-a"]');
  assert.equal(rows.length, 2);
  assert.equal(rows[0][0], "approved");
  assert.deepEqual(rows[0][1], rows[1][1]);
  assert.deepEqual(await server.run('result = payloads("portfolio.catalog_reassessment_required")'), []);
}

async function risk({ server, open, row, click, read, field, review, details, submit, pause, capture }, pending) {
  await server.run(affected + "\n" + riskier);
  await open("product");
  await submit(2);
  if (pending) {
    await pause();
    await capture("paused-plan", details);
    await open("compliance");
    await click(row(2), "核對詳情");
    await click(details, "查看上架審查");
    await capture("recheck", review);
    await open("research");
    await click(row(2), "研究核對完成");
    await field(review, "note").fill("暫停後重新核對風險、來源與展示權利");
    await click(review, "確認研究核對完成");
    await row(2).getByRole("button", { name: "研究核對完成" }).waitFor({ state: "hidden" });
    await open("compliance");
  }
  await click(row(2), "核定此版本");
  await read(review, "待交付建議 1 件");
  assertText(await review.innerText(), [id(1), id(2), id(3), id(4)]);
  assert.ok(!(await review.innerText()).includes(id(5)));
  await click(review, "確認核定此版本");
  await capture(pending ? "pending-plan" : "risk", review);
  await field(review, "plan_existing").selectOption("manual_review");
  await field(review, "plan_applications").selectOption("reassess");
  await field(review, "contract_basis_ref").fill("synthetic://contract/1");
  await field(review, "notification_plan_ref").fill("synthetic://notice/1");
  if (pending) {
    await field(review, "resume_existing").selectOption("resume_verified");
    await field(review, "service:" + id(1)).selectOption("pending_individual_review");
  }
  await click(review, "確認核定此版本");
  await read(row(2), "已核准上架");
  await capture(pending ? "plan-approved" : "risk-approved", row(2));
  const handoffs = await server.run('result = payloads("portfolio.catalog_reassessment_required")');
  assert.deepEqual(handoffs.map(p => [p.affected_service_refs, p.affected_application_refs]), [[[id(1)], [id(2)]]]);
  if (pending) {
    const [event] = await server.run('result = payloads("portfolio.catalog_resumed")');
    assert.deepEqual(event.resumed_service_refs, []);
    assert.deepEqual(event.non_resumable_services.map(s => s.reason), ["pending_individual_review", "contract_terminated"]);
  }
}

async function recovery({ server, open, row, click, button, field, state, pause, details, resume, capture }) {
  await server.run(affected);
  await pause();
  await capture("new-subscriptions-limited", state("new-subscriptions-limited"));
  await click(row(), "查看恢復條件");
  await capture("limited", resume);
  assert.equal(await button(resume, "記錄風險確認").count(), 0);
  await open("research");
  await click(row(), "查看恢復條件");
  await field(resume, "note").fill("已核對風險、時點與展示權利");
  await click(resume, "記錄風險確認");
  await details.waitFor();
  await capture("still-paused", row());
  await open("supervisor");
  await click(row(), "查看恢復條件");
  await field(resume, "existing_services").selectOption("resume_verified");
  await field(resume, "service:" + id(1)).selectOption("resume");
  for (const key of ["reason_code", "evidence_ref", "source_recovery_evidence_ref", "data_freshness", "display_rights"]) {
    await field(resume, key).fill(key === "reason_code" ? "synthetic_resume" : "synthetic://" + key);
  }
  await field(resume, "source_freshness_valid_until").fill("2099-01-01T08:00");
  await click(resume, "核對恢復內容");
  await click(resume, "確認恢復訂閱");
  await capture("resumed", resume);
  const [event] = await server.run('result = payloads("portfolio.catalog_resumed")');
  assert.deepEqual(event.resumed_service_refs, [id(1)]);
  assert.deepEqual(event.withheld_delivery_refs, [id(3)]);
  assert.equal(event.replay_stale_signals, false);
}

const scenarios = {
  approval, evidence, returned: ui => revise(ui, true), material: ui => risk(ui, false),
  copy: ui => revise(ui, false), pending: ui => risk(ui, true), recovery, change, unavailable, access,
};

if (launchInfo && basename(process.argv[1] ?? "") === "catalog-layout.test.mjs") {
  instrument("layout");
} else if (launchInfo && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const required = JSON.parse(process.env.CATALOG_TEXT);
  let browser;
  test.before(async () => { browser = await instrument("supplement").launch({ channel: "chrome" }); });
  test.after(async () => { await browser?.close(); });
  for (const [name, run] of Object.entries(scenarios)) {
    test("catalog " + name, { timeout: 90000 }, t => scenario(t, browser, name, required[name], run));
  }
}
