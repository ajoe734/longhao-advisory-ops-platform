import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { stateBundle } from "./state-bundle.mjs";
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
  const fixture = await stateBundle();
  // The backend mints "Bearer synthetic-<key>" for every dev identity (synthetic_identities.py);
  // the bare selector key is never the Authorization value. Read the real marker from the same
  // dev-identities call the App itself uses, instead of re-guessing the synthetic format.
  const devIdentities = await fetch(origin + "/internal/platform/dev-identities", { headers: { Accept: "application/json" } })
    .then(response => response.json());
  const identityByKey = new Map(devIdentities.items.map(row => [row.key, row]));
  const requireIdentity = key => {
    const identity = identityByKey.get(key);
    assert.ok(identity, `dev-identities must expose ${key}`);
    return identity;
  };
  for (const width of [1280, 1440, 1600]) {
    const page = await browser.newPage({ locale: "zh-TW", viewport: { width, height: 900 } });
    const screenshot = name => page.screenshot({ path: path.join(evidence, width + "-" + name + ".png"), fullPage: true });
    page.setDefaultTimeout(12000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));

    await page.setContent('<html lang="zh-Hant"><body><div id="root"></div></body></html>');
    await page.addStyleTag({ content: fixture.css });
    await page.addScriptTag({ content: fixture.script });
    await page.locator('[data-state="terminal"]').waitFor();
    assert.equal(await page.locator("[data-state]").count(), 11);
    await page.locator('[data-state="invalid"] button').click();
    assert.ok(await page.locator("#reason:focus").count());
    // T: both "changed" actions must honor the shared control sizing (36px, 6px radius) and the
    // compare action must render as the primary CTA (lh-btn-primary), the reapply action secondary.
    const controlBox = box => box.evaluate(element => {
      const style = getComputedStyle(element);
      return { minHeight: style.minHeight, borderRadius: style.borderRadius, background: style.backgroundColor };
    });
    const compareBox = await controlBox(page.locator('[data-state="changed"] button'));
    assert.equal(compareBox.minHeight, "36px");
    assert.equal(compareBox.borderRadius, "6px");
    assert.equal(compareBox.background, "rgb(11, 107, 101)");
    await page.locator('[data-state="changed"] button').click();
    await page.getByText("重新套入仍有效內容").waitFor();
    const reapplyBox = await controlBox(page.getByRole("button", { name: "重新套入仍有效內容" }));
    assert.equal(reapplyBox.minHeight, "36px");
    assert.equal(reapplyBox.borderRadius, "6px");
    assert.equal(reapplyBox.background, "rgb(255, 255, 255)");
    for (const [kind, action] of Object.entries({ empty: "clear", failed: "retry", denied: "transfer",
      pending: "query", unknown: "query", terminal: "new" })) {
      const buttons = page.locator(`[data-state="${kind}"] button`);
      assert.equal(await buttons.count(), 1);
      await buttons.click();
      assert.equal(await page.locator("body").getAttribute("data-action"), action);
    }
    assert.match(await page.locator('[data-state="returned"]').innerText(), /收到新版/);
    assert.match(await page.locator('[data-state="recovered"]').innerText(), /項目乙/);
    assert.equal(await page.locator('[data-state="loading"]').getAttribute("aria-busy"), "true");
    await screenshot("states");
    await page.route("**/api/v1/work-items", route => route.fulfill({
      status: 503, json: { code: "SYNTHETIC_WORKBENCH_FAULT", correlation_id: "workbench-browser-retry" },
    }), { times: 1 });
    await page.goto(origin + "/admin/?as=service-agent#/work");
    await page.getByRole("heading", { name: "工作清單載入失敗", exact: true }).waitFor();
    assert.equal(await page.getByText("目前沒有符合條件的工作", { exact: true }).count(), 0);
    await screenshot("worklist-failed");
    await page.getByRole("button", { name: "重新載入", exact: true }).click();
    await page.locator('[data-state="failed"]').waitFor({ state: "detached" });

    const filter = page.getByRole("combobox", { name: "顯示狀態" });
    await filter.selectOption("completed");
    const search = page.getByRole("searchbox", { name: "搜尋工作" });
    const sort = page.getByRole("combobox", { name: "排序" });
    await search.fill("合成瀏覽器驗收案件");
    await sort.selectOption("priority");
    const cards = page.getByRole("article").filter({ hasText: "合成瀏覽器驗收案件 " });
    await cards.nth(11).waitFor();
    assert.equal(await cards.count(), 12);
    const row = cards.last();
    const target = await row.getAttribute("id");
    assert.ok(target?.startsWith("support:"));
    const opener = row.getByRole("button", { name: "開啟工作" });
    await page.locator(".workspace-nav a").last().focus();
    const tabTo = async locator => {
      await page.keyboard.press("Tab");
      assert.ok(await locator.evaluate(element => document.activeElement === element));
    };
    // U: the shared focus ring (2px solid #145DAB, 2px offset) must win inside the full App over
    // the M08/M09 feature CSS loaded by screens/research.tsx, which redeclares `:focus-visible`
    // with a different color/width for input, button and select.
    const assertFocusRing = async locator => assert.deepEqual(await locator.evaluate(element => {
      const style = getComputedStyle(element);
      return { width: style.outlineWidth, color: style.outlineColor, style: style.outlineStyle, offset: style.outlineOffset };
    }), { width: "2px", color: "rgb(20, 93, 171)", style: "solid", offset: "2px" });
    await tabTo(search);
    await assertFocusRing(search);
    await tabTo(filter);
    await assertFocusRing(filter);
    await tabTo(sort);
    await assertFocusRing(sort);
    await tabTo(page.locator(".worklist-controls button"));
    await assertFocusRing(page.locator(".worklist-controls button"));
    await tabTo(cards.first().locator("h3 button"));
    await opener.focus();
    await tabTo(page.locator(".work-detail > section"));
    if (width === 1280) {
      await tabTo(page.locator(".work-drawer summary"));
      await page.keyboard.press("Enter");
      await page.locator(".work-drawer aside").waitFor();
      await page.keyboard.press("Enter");
    } else {
      await tabTo(page.locator(".work-context"));
      assert.equal(await page.locator(".work-drawer").isVisible(), false);
    }
    await tabTo(page.locator(".work-actions button"));
    await opener.focus();
    const previousScroll = await page.evaluate(() => window.scrollY);
    assert.ok(previousScroll > 500);
    await page.keyboard.press("Enter");
    await page.waitForURL(/#\/support\/[a-f0-9-]+$/);

    const detailPath = await page.evaluate(() => window.location.hash);
    assert.equal(detailPath, "#/support/" + target.slice("support:".length));
    // The hash changes before React swaps the worklist for the detail view. Wait for the swap,
    // or a fast Tab still lands in the outgoing worklist.
    const returnButton = page.getByRole("button", { name: "返回原工作清單", exact: true });
    await returnButton.waitFor();
    await page.getByRole("link", { name: "跳到主要內容", exact: true }).focus();
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.activeElement?.id === "main");
    assert.equal(await page.evaluate(() => window.location.hash), detailPath);
    // The shell's return control sits outside `.workbench`, so it is measured on its own: the
    // painted box must be the shared 36px control with a 6px radius, not the browser default.
    await tabTo(returnButton);
    await assertFocusRing(returnButton);
    const returnStyle = await controlBox(returnButton);
    assert.equal((await returnButton.boundingBox()).height, 36);
    assert.equal(returnStyle.borderRadius, "6px");
    assert.equal(returnStyle.background, "rgb(255, 255, 255)");
    await screenshot("return-button");
    await returnButton.click();
    await page.waitForURL(/#\/work$/);
    await page.waitForFunction(({ target, previousScroll }) => (
      document.activeElement?.id === target && Math.abs(window.scrollY - previousScroll) <= 2
    ), { target, previousScroll });
    assert.equal(await filter.inputValue(), "completed");
    assert.equal(await search.inputValue(), "合成瀏覽器驗收案件");
    assert.equal(await sort.inputValue(), "priority");
    await screenshot("restored-workbench");

    // A same-identity refresh must keep the live row or text selection, including during the GET.
    for (const field of [row, search, page.locator(".workspace-nav a").last()]) {
      const release = Promise.withResolvers();
      await page.route("**/api/v1/work-items", async route => {
        await release.promise;
        await route.continue();
      }, { times: 1 });
      await field.focus();
      if (field === search) {
        await page.keyboard.press("Home");
        await page.keyboard.press("Shift+ArrowRight");
      }
      const focused = await page.evaluateHandle(() => document.activeElement);
      try {
        await page.locator(".worklist-controls button").evaluate(button => button.click());
        await page.locator('.work-layout[aria-busy="true"]').waitFor();
        await opener.evaluate(button => button.click());
        assert.ok(await focused.evaluate(node => node === document.activeElement));
      } finally {
        release.resolve();
      }
      await page.locator('.work-layout[aria-busy="false"]').waitFor();
      assert.ok(await focused.evaluate(node => node === document.activeElement));
      if (field === search) assert.deepEqual(await search.evaluate(node => [node.selectionStart, node.selectionEnd]), [0, 1]);
      await focused.dispose();
    }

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
      await screenshot("workbench-" + key);
    }

    // Navigate through the same shell, preserving the in-memory draft only in this tab.
    await page.evaluate(() => { window.location.hash = "/finance/refunds"; });
    const lookup = page.getByRole("textbox", { name: "退款 ID" });
    await lookup.fill("synthetic-unsent");
    const prompt = page.waitForEvent("dialog").then(async dialog => {
      const message = dialog.message();
      await dialog.accept();
      return message;
    });
    await page.getByRole("link", { name: "我的工作", exact: true }).click();
    assert.match(await prompt, /保留草稿/);
    await cards.last().waitFor();
    await page.goBack();
    await lookup.waitFor();
    assert.equal(await lookup.inputValue(), "synthetic-unsent");
    await lookup.fill("");

    await page.goto(origin + "/admin/?as=delivery-operator#/work");
    await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("unknown_external_result");
    const unknown = page.getByRole("article").filter({ hasText: "確認訊號交付結果" });
    await unknown.waitFor();
    assert.match(await unknown.innerText(), /查詢原交付/);
    const deliveryRowId = await unknown.getAttribute("id");
    assert.ok(deliveryRowId?.startsWith("delivery:"));
    await unknown.getByRole("button", { name: "開啟工作" }).click();
    await page.waitForURL(url => url.hash === "#/deliveries?delivery=" + deliveryRowId.slice("delivery:".length));
    await screenshot("original-delivery");

    await page.goto(origin + "/admin/?as=member-a#/work");
    await page.getByRole("heading", { name: "沒有工作台權限", exact: true }).waitFor();
    assert.deepEqual(errors, []);

    // X: returning to a long list, then having the focused row disappear once a decision
    // that resolved after the return excludes it, must move focus to a row still inside the
    // viewport — not snap to the first DOM row while leaving the scroll position far above it.
    {
      const candidate = (version, state, allowedActions) => ({
        id: "c1", version, state, artifact_ref: { system: "synthetic", kind: "report", external_id: "report-c1" },
        validation_failure_codes: [], evidence_bundle_refs: [{ system: "synthetic", external_id: "source-c1", kind: "report" }],
        received_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", allowed_actions: allowedActions,
      });
      const workItem = (id, status) => ({
        work_item_id: "research:" + id, work_type: "研究候選", workspace: "研究與決策",
        title: "確認研究候選與來源版本", source: "Pantheon adapter", subject: "候選：" + id,
        reason: "候選狀態：received", assignee: "未提供承辦人", assigned_to_other: null, due_at: null,
        priority: "high", status, next_step: "查看候選證據並決定是否拒絕", open_path: "/research/candidates/" + id,
        review_case_id: null, correlation_reference: null, safe_recovery: null,
      });
      const analystReviewer = requireIdentity("analyst-reviewer");
      assert.ok(analystReviewer.roles.includes("analyst_reviewer"), "analyst-reviewer must carry the analyst_reviewer role");
      let candidateGone = false;
      const reads = [], candidateReads = [], writes = [];
      await page.route("**/api/v1/work-items", route => {
        reads.push(route.request().headers()["authorization"]);
        const others = Array.from({ length: 30 }, (_, i) => workItem("r" + String(i).padStart(2, "0"), "ready_for_decision"));
        const items = candidateGone ? others : [...others.slice(0, 20), workItem("c1", "ready_for_decision"), ...others.slice(20)];
        return route.fulfill({ json: { items } });
      });
      const hold = Promise.withResolvers();
      await page.route("**/api/v1/research-candidates/c1", route => {
        candidateReads.push(route.request().headers()["authorization"]);
        const body = candidateGone ? candidate(2, "rejected", []) : candidate(1, "received", ["reject_research_candidate"]);
        return route.fulfill({ json: body, headers: { ETag: `"${body.version}"` } });
      });
      await page.route("**/api/v1/research-candidates/c1/rejection", async route => {
        const request = route.request();
        writes.push({ actor: request.headers()["authorization"], ifMatch: request.headers()["if-match"],
          idempotency: request.headers()["idempotency-key"], reasonCode: request.postDataJSON()?.reason_code });
        await hold.promise;
        candidateGone = true;
        return route.fulfill({ json: candidate(2, "rejected", []), headers: { ETag: '"2"' } });
      });
      await page.goto(origin + "/admin/?as=analyst-reviewer#/work");
      await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("ready_for_decision");
      const longRow = page.locator('[id="research:c1"]');
      await longRow.waitFor();
      const opener = longRow.getByRole("button", { name: "開啟工作" });
      // Read the position before the click: the click leaves this page at once, for the
      // shorter candidate-detail page, so reading window.scrollY after the click can race
      // and return 0 instead of the list's actual leave-scroll position.
      await opener.scrollIntoViewIfNeeded();
      const beforeLeaveScroll = await page.evaluate(() => window.scrollY);
      assert.ok(beforeLeaveScroll > 1000, "a 31-row list should need real scroll to reach row 21: " + beforeLeaveScroll);
      await opener.click();
      await page.waitForURL(/candidates\/c1$/);
      const reject = page.getByRole("button", { name: "拒絕", exact: true });
      await reject.waitFor();
      page.once("dialog", dialog => dialog.accept());
      await reject.click();
      await page.getByText("拒絕送出中").waitFor();
      await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
      await page.waitForURL(/#\/work$/);
      await page.waitForFunction(() => document.activeElement?.id === "research:c1");
      const savedScroll = await page.evaluate(() => window.scrollY);
      // The restored scroll must match where the user actually left, not merely "some
      // position below the top" — the saved coordinate is captured at the moment of leaving.
      assert.ok(Math.abs(savedScroll - beforeLeaveScroll) < 2,
        "return must restore the exact scroll position the user left at: " + JSON.stringify({ beforeLeaveScroll, savedScroll }));
      hold.resolve();
      await longRow.waitFor({ state: "detached" });
      await page.waitForFunction(() => document.activeElement !== document.body
        && Boolean(document.activeElement?.closest(".workbench")));
      const after = await page.evaluate(() => {
        const node = document.activeElement;
        const rect = node.getBoundingClientRect();
        return { top: rect.top, bottom: rect.bottom, vh: window.innerHeight, scrollY: window.scrollY };
      });
      assert.ok(after.bottom > 0 && after.top < after.vh,
        "the row that receives focus must be visible in the viewport: " + JSON.stringify(after));
      assert.ok(Math.abs(after.scrollY - savedScroll) < 300,
        "focus redirect must not jump the scroll position back to the top: " + JSON.stringify(after));
      // The row that received focus must stay genuinely interactive: the next Tab should move
      // on from it rather than falling back out to <body> or escaping the visible workbench.
      await page.keyboard.press("Tab");
      await page.waitForFunction(() => document.activeElement !== document.body);
      assert.ok(await page.evaluate(() => Boolean(document.activeElement?.closest(".workbench"))),
        "the next Tab after the focus redirect must stay inside the workbench");
      assert.ok(reads.length > 0, "the work-items route must have been exercised");
      assert.equal(reads.every(actor => actor === analystReviewer.authorization), true, "every work-items read must carry the analyst-reviewer identity");
      assert.ok(candidateReads.length > 0, "the research-candidate route must have been exercised");
      assert.equal(candidateReads.every(actor => actor === analystReviewer.authorization), true, "every research-candidate read must carry the analyst-reviewer identity");
      assert.equal(writes.length, 1, "exactly one rejection POST, never a silent resend");
      assert.equal(writes[0].actor === analystReviewer.authorization, true, "the rejection POST must carry the analyst-reviewer identity");
      assert.equal(writes[0].ifMatch, '"1"');
      assert.ok(writes[0].idempotency, "rejection POST must carry an idempotency key");
      assert.equal(writes[0].reasonCode, "analyst_rejected", "rejection POST must carry the analyst_rejected reason code");
      await screenshot("long-list-return-focus");
      await page.unroute("**/api/v1/work-items");
      await page.unroute("**/api/v1/research-candidates/c1");
      await page.unroute("**/api/v1/research-candidates/c1/rejection");
    }

    // #1/#2: once an ordinary return has restored (or not yet restored) focus into a long
    // list, a *later* background refresh — triggered after the user is back on #/work, not
    // the initial restore itself — must not chase a row the user never actually focused, but
    // must still redirect away from a row that genuinely had focus and then disappeared, even
    // if the user pressed Tab or scrolled the wheel while that refresh was in flight.
    for (const scenario of ["never-focused-cancel", "genuinely-focused-survives-tab"]) {
      const candidate = (version, state, allowedActions) => ({
        id: "c1", version, state, artifact_ref: { system: "synthetic", kind: "report", external_id: "report-c1" },
        validation_failure_codes: [], evidence_bundle_refs: [{ system: "synthetic", external_id: "source-c1", kind: "report" }],
        received_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", allowed_actions: allowedActions,
      });
      const workItem = (id, status) => ({
        work_item_id: "research:" + id, work_type: "研究候選", workspace: "研究與決策",
        title: "確認研究候選與來源版本", source: "Pantheon adapter", subject: "候選：" + id,
        reason: "候選狀態：received", assignee: "未提供承辦人", assigned_to_other: null, due_at: null,
        priority: "high", status, next_step: "查看候選證據並決定是否拒絕", open_path: "/research/candidates/" + id,
        review_case_id: null, correlation_reference: null, safe_recovery: null,
      });
      let candidateGone = false;
      const reads = [];
      await page.route("**/api/v1/work-items", route => {
        reads.push(route.request().headers()["authorization"]);
        const others = Array.from({ length: 30 }, (_, i) => workItem("r" + String(i).padStart(2, "0"), "ready_for_decision"));
        const items = candidateGone ? others : [...others.slice(0, 20), workItem("c1", "ready_for_decision"), ...others.slice(20)];
        return route.fulfill({ json: { items } });
      });
      const hold = Promise.withResolvers();
      await page.route("**/api/v1/research-candidates/c1", route => {
        const body = candidateGone ? candidate(2, "rejected", []) : candidate(1, "received", ["reject_research_candidate"]);
        return route.fulfill({ json: body, headers: { ETag: `"${body.version}"` } });
      });
      await page.route("**/api/v1/research-candidates/c1/rejection", async route => {
        await hold.promise;
        candidateGone = true;
        return route.fulfill({ json: candidate(2, "rejected", []), headers: { ETag: '"2"' } });
      });
      // The page may already be sitting on this exact URL (the previous scenario's return
      // leaves it at "?as=analyst-reviewer#/work"); going there again would only change the
      // hash and keep the already-mutated list from that scenario, so leave first.
      await page.goto("about:blank");
      await page.goto(origin + "/admin/?as=analyst-reviewer#/work");
      await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("ready_for_decision");
      const longRow = page.locator('[id="research:c1"]');
      await longRow.waitFor();
      await longRow.getByRole("button", { name: "開啟工作" }).click();
      await page.waitForURL(/candidates\/c1$/);
      const reject = page.getByRole("button", { name: "拒絕", exact: true });
      await reject.waitFor();
      page.once("dialog", dialog => dialog.accept());
      await reject.click();
      await page.getByText("拒絕送出中").waitFor();
      // Hold the return's own work-items read so the cancel/focus input lands before the
      // restore has a chance to focus anything — this is what distinguishes both scenarios
      // from the already-covered "ordinary return" above.
      const returnRead = Promise.withResolvers();
      await page.route("**/api/v1/work-items", async route => {
        reads.push(route.request().headers()["authorization"]);
        await returnRead.promise;
        const others = Array.from({ length: 30 }, (_, i) => workItem("r" + String(i).padStart(2, "0"), "ready_for_decision"));
        const items = candidateGone ? others : [...others.slice(0, 20), workItem("c1", "ready_for_decision"), ...others.slice(20)];
        return route.fulfill({ json: { items } });
      }, { times: 1 });
      const returning = page.waitForRequest("**/api/v1/work-items");
      await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
      await returning;
      await page.locator(".worklist-state[aria-busy=true]").waitFor();
      if (scenario === "never-focused-cancel") {
        // The user scrolls on their own before the restore ever lands — nothing has been
        // focused yet, so the saved row must not be chased once it later disappears.
        await page.keyboard.press("PageDown");
      }
      returnRead.resolve();
      if (scenario === "never-focused-cancel") {
        await longRow.waitFor();
        await delay(150);
        assert.equal(await page.evaluate(() => document.activeElement === document.body), true,
          "a cancelled return must leave focus on <body>, not snap into the restored row");
      } else {
        await page.waitForFunction(() => document.activeElement?.id === "research:c1");
      }
      // Hold this refresh too: answered at once, it can complete before the aria-busy=true
      // wait below ever observes it, and before the Tab press below is even dispatched — the
      // exact race the previous round's flake came from. Falling back defers to the
      // longstanding work-items route above, so candidateGone keeps driving the response.
      const refreshRead = Promise.withResolvers();
      await page.route("**/api/v1/work-items", async route => {
        await refreshRead.promise;
        return route.fallback();
      }, { times: 1 });
      const refreshing = page.waitForRequest("**/api/v1/work-items");
      hold.resolve();
      await refreshing;
      await page.locator('.work-layout[aria-busy="true"]').waitFor();
      if (scenario === "genuinely-focused-survives-tab") {
        // A Tab keypress while the refresh that will remove this very row is already in
        // flight must not be treated as "give up" now that the row has genuinely been
        // focused — the next visible row must still receive focus once c1 disappears.
        await page.keyboard.press("Tab");
        // closest() matches the row itself (tabIndex=-1), so it would pass even if focus
        // never actually moved off the article. Require the real Tab destination: the row's
        // own title button (workbench.tsx:405-408), proving focus genuinely advanced.
        assert.ok(await page.evaluate(() =>
          document.activeElement === document.querySelector('[id="research:c1"] h3 button')),
          "Tab must move focus onto the still-present original row's own title button before the in-flight refresh removes it");
      }
      refreshRead.resolve();
      await longRow.waitFor({ state: "detached" });
      if (scenario === "never-focused-cancel") {
        await delay(150);
        assert.equal(await page.evaluate(() => document.activeElement === document.body), true,
          "a row nobody ever focused must not be chased across a later background refresh");
      } else {
        await page.waitForFunction(() => document.activeElement !== document.body
          && Boolean(document.activeElement?.closest(".workbench")));
        const after = await page.evaluate(() => {
          const node = document.activeElement;
          const rect = node.getBoundingClientRect();
          return { id: node.closest(".work-item")?.id ?? null, top: rect.top, bottom: rect.bottom, vh: window.innerHeight };
        });
        assert.ok(after.id, "the row that receives focus after a Tab-confirmed redirect must be a genuine worklist row");
        assert.ok(after.bottom > 0 && after.top < after.vh,
          "the row that receives focus after a Tab-confirmed redirect must be visible in the viewport: " + JSON.stringify(after));
        await page.keyboard.press("Tab");
        await page.waitForFunction(() => document.activeElement !== document.body);
        // ".workbench" also wraps the search/filter/sort controls, so landing there would
        // satisfy the old assertion without proving the Tab actually entered the row that
        // just took over focus duty. Require the real destination: that same row's button.
        assert.ok(await page.evaluate(id => document.activeElement === document.querySelector(`[id="${id}"] h3 button`), after.id),
          "the next Tab after this redirect must land inside that same redirected row's title button");
      }
      await screenshot("return-refresh-" + scenario);
      await page.unroute("**/api/v1/work-items");
      await page.unroute("**/api/v1/research-candidates/c1");
      await page.unroute("**/api/v1/research-candidates/c1/rejection");
    }

    // #3: when the rejection fully completes (the detail view already shows the terminal
    // state) before the user clicks "return" at all, there is no race to retime — this is
    // the ordinary path the two scenarios above are deliberately racing against — and it
    // must still redirect focus into the viewport once c1 is excluded by the filter.
    {
      const candidate = (version, state, allowedActions) => ({
        id: "c1", version, state, artifact_ref: { system: "synthetic", kind: "report", external_id: "report-c1" },
        validation_failure_codes: [], evidence_bundle_refs: [{ system: "synthetic", external_id: "source-c1", kind: "report" }],
        received_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", allowed_actions: allowedActions,
      });
      const workItem = (id, status) => ({
        work_item_id: "research:" + id, work_type: "研究候選", workspace: "研究與決策",
        title: "確認研究候選與來源版本", source: "Pantheon adapter", subject: "候選：" + id,
        reason: "候選狀態：received", assignee: "未提供承辦人", assigned_to_other: null, due_at: null,
        priority: "high", status, next_step: "查看候選證據並決定是否拒絕", open_path: "/research/candidates/" + id,
        review_case_id: null, correlation_reference: null, safe_recovery: null,
      });
      let candidateGone = false;
      const writes = [];
      await page.route("**/api/v1/work-items", route => {
        const others = Array.from({ length: 30 }, (_, i) => workItem("r" + String(i).padStart(2, "0"), "ready_for_decision"));
        const items = candidateGone ? others : [...others.slice(0, 20), workItem("c1", "ready_for_decision"), ...others.slice(20)];
        return route.fulfill({ json: { items } });
      });
      await page.route("**/api/v1/research-candidates/c1", route => {
        const body = candidateGone ? candidate(2, "rejected", []) : candidate(1, "received", ["reject_research_candidate"]);
        return route.fulfill({ json: body, headers: { ETag: `"${body.version}"` } });
      });
      await page.route("**/api/v1/research-candidates/c1/rejection", async route => {
        writes.push(true);
        candidateGone = true;
        return route.fulfill({ json: candidate(2, "rejected", []), headers: { ETag: '"2"' } });
      });
      await page.goto("about:blank");
      await page.goto(origin + "/admin/?as=analyst-reviewer#/work");
      await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("ready_for_decision");
      const longRow = page.locator('[id="research:c1"]');
      await longRow.waitFor();
      const opener = longRow.getByRole("button", { name: "開啟工作" });
      // Capture the leave-scroll position the same way the long-list section above does:
      // reading window.scrollY after the click can race against the navigation itself.
      await opener.scrollIntoViewIfNeeded();
      const beforeLeaveScroll = await page.evaluate(() => window.scrollY);
      assert.ok(beforeLeaveScroll > 1000, "a 31-row list should need real scroll to reach row 21: " + beforeLeaveScroll);
      await opener.click();
      await page.waitForURL(/candidates\/c1$/);
      const reject = page.getByRole("button", { name: "拒絕", exact: true });
      await reject.waitFor();
      page.once("dialog", dialog => dialog.accept());
      await reject.click();
      // Let the rejection fully land (the terminal "已拒絕" view renders) before returning.
      await page.locator('[data-state="terminal"]').waitFor();
      await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
      await page.waitForURL(/#\/work$/);
      await page.waitForFunction(() => document.activeElement !== document.body
        && Boolean(document.activeElement?.closest(".workbench")));
      const completeThenReturn = await page.evaluate(() => {
        const node = document.activeElement;
        const rect = node.getBoundingClientRect();
        return { id: node.closest(".work-item")?.id ?? null, top: rect.top, bottom: rect.bottom, vh: window.innerHeight, scrollY: window.scrollY };
      });
      assert.ok(completeThenReturn.id, "the row that receives focus must be a genuine worklist row");
      assert.ok(completeThenReturn.bottom > 0 && completeThenReturn.top < completeThenReturn.vh,
        "a rejection that completed before the return must still redirect focus into the viewport: " + JSON.stringify(completeThenReturn));
      // The restored scroll must match where the user actually left, not snap back to the top —
      // the same Y1 regression the long-list section above guards for the "still there, completes
      // later" path; this path (already gone by the return's own read) must not regress either.
      assert.ok(Math.abs(completeThenReturn.scrollY - beforeLeaveScroll) < 2,
        "return must restore the exact scroll position the user left at: " + JSON.stringify({ beforeLeaveScroll, completeThenReturn }));
      assert.equal(await page.getByRole("combobox", { name: "顯示狀態" }).inputValue(), "ready_for_decision");
      assert.equal(await page.locator('[id="research:c1"]').count(), 0, "the rejected row must not be in the restored list at all");
      assert.equal(writes.length, 1, "exactly one rejection POST, never a silent resend");
      await page.keyboard.press("Tab");
      await page.waitForFunction(() => document.activeElement !== document.body);
      assert.ok(await page.evaluate(id => document.activeElement === document.querySelector(`[id="${id}"] h3 button`), completeThenReturn.id),
        "the next Tab after a pre-completed rejection's focus redirect must land inside that same redirected row's title button");
      await screenshot("return-complete-then-return");
      await page.unroute("**/api/v1/work-items");
      await page.unroute("**/api/v1/research-candidates/c1");
      await page.unroute("**/api/v1/research-candidates/c1/rejection");
    }

    // #4: a row can also leave the filtered list without the user ever submitting a command
    // of its own — a maker/checker reassignment elsewhere turns it into "waiting_person" for
    // this identity, surfaced only by a later background refresh. The same redirect rule must
    // still apply: hand focus to the row that took its place, not back to <body> nor to the
    // top of the list.
    {
      const candidate = (allowedActions) => ({
        id: "c1", version: 1, state: "received", artifact_ref: { system: "synthetic", kind: "report", external_id: "report-c1" },
        validation_failure_codes: [], evidence_bundle_refs: [{ system: "synthetic", external_id: "source-c1", kind: "report" }],
        received_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", allowed_actions: allowedActions,
      });
      const workItem = (id, status) => ({
        work_item_id: "research:" + id, work_type: "研究候選", workspace: "研究與決策",
        title: "確認研究候選與來源版本", source: "Pantheon adapter", subject: "候選：" + id,
        reason: "候選狀態：received", assignee: "未提供承辦人", assigned_to_other: null, due_at: null,
        priority: "high", status, next_step: "查看候選證據並決定是否拒絕", open_path: "/research/candidates/" + id,
        review_case_id: null, correlation_reference: null, safe_recovery: null,
      });
      let withdrawn = false;
      await page.route("**/api/v1/work-items", route => {
        const others = Array.from({ length: 30 }, (_, i) => workItem("r" + String(i).padStart(2, "0"), "ready_for_decision"));
        const items = [...others.slice(0, 20), workItem("c1", withdrawn ? "waiting_person" : "ready_for_decision"), ...others.slice(20)];
        return route.fulfill({ json: { items } });
      });
      await page.route("**/api/v1/research-candidates/c1", route => {
        const body = candidate(withdrawn ? [] : ["reject_research_candidate"]);
        return route.fulfill({ json: body, headers: { ETag: `"${body.version}"` } });
      });
      await page.goto("about:blank");
      await page.goto(origin + "/admin/?as=analyst-reviewer#/work");
      await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("ready_for_decision");
      const longRow = page.locator('[id="research:c1"]');
      await longRow.waitFor();
      await longRow.getByRole("button", { name: "開啟工作" }).click();
      await page.waitForURL(/candidates\/c1$/);
      await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
      await page.waitForURL(/#\/work$/);
      await page.waitForFunction(() => document.activeElement?.id === "research:c1");
      // Someone else resolves c1 (outside this identity's own actions) before the next refresh.
      withdrawn = true;
      const refreshRelease = Promise.withResolvers();
      await page.route("**/api/v1/work-items", async route => {
        await refreshRelease.promise;
        return route.fallback();
      }, { times: 1 });
      // A programmatic click triggers the same reload() a real refresh would, without moving
      // focus away from the row the way a trusted click would.
      await page.locator(".worklist-controls button").evaluate(button => button.click());
      await page.locator('.work-layout[aria-busy="true"]').waitFor();
      refreshRelease.resolve();
      await longRow.waitFor({ state: "detached" });
      await page.waitForFunction(() => document.activeElement !== document.body
        && Boolean(document.activeElement?.closest(".workbench")));
      const withoutCommand = await page.evaluate(() => {
        const node = document.activeElement;
        const rect = node.getBoundingClientRect();
        return { top: rect.top, bottom: rect.bottom, vh: window.innerHeight };
      });
      assert.ok(withoutCommand.bottom > 0 && withoutCommand.top < withoutCommand.vh,
        "a row withdrawn into waiting_person without any command must still redirect focus into the viewport: " + JSON.stringify(withoutCommand));
      await page.keyboard.press("Tab");
      await page.waitForFunction(() => document.activeElement !== document.body);
      assert.ok(await page.evaluate(() => Boolean(document.activeElement?.closest(".workbench"))),
        "the next Tab after this redirect must stay inside the workbench");
      assert.equal(await page.getByRole("combobox", { name: "顯示狀態" }).inputValue(), "ready_for_decision");
      await screenshot("return-waiting-person-without-command");
      await page.unroute("**/api/v1/work-items");
      await page.unroute("**/api/v1/research-candidates/c1");
    }

    // #5: distinct from #4 above — there, c1 is still present (and still focused) at the
    // moment of return, and only a *later* background refresh excludes it, so the redirect
    // runs through the "a row that had focus disappeared" effect (workbench.tsx:314-320). Here
    // the exclusion happens before the user ever clicks "return" at all, so the very read the
    // return itself triggers already omits c1 — the initial restore effect never finds it in
    // the DOM in the first place (workbench.tsx:263-275) and must redirect immediately, with no
    // command of the user's own sent. Both paths must restore the same leave-scroll position.
    {
      const candidate = (allowedActions) => ({
        id: "c1", version: 1, state: "received", artifact_ref: { system: "synthetic", kind: "report", external_id: "report-c1" },
        validation_failure_codes: [], evidence_bundle_refs: [{ system: "synthetic", external_id: "source-c1", kind: "report" }],
        received_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", allowed_actions: allowedActions,
      });
      const workItem = (id, status) => ({
        work_item_id: "research:" + id, work_type: "研究候選", workspace: "研究與決策",
        title: "確認研究候選與來源版本", source: "Pantheon adapter", subject: "候選：" + id,
        reason: "候選狀態：received", assignee: "未提供承辦人", assigned_to_other: null, due_at: null,
        priority: "high", status, next_step: "查看候選證據並決定是否拒絕", open_path: "/research/candidates/" + id,
        review_case_id: null, correlation_reference: null, safe_recovery: null,
      });
      let withdrawn = false;
      const writes = [];
      await page.route("**/api/v1/work-items", route => {
        const others = Array.from({ length: 30 }, (_, i) => workItem("r" + String(i).padStart(2, "0"), "ready_for_decision"));
        const items = [...others.slice(0, 20), workItem("c1", withdrawn ? "waiting_person" : "ready_for_decision"), ...others.slice(20)];
        return route.fulfill({ json: { items } });
      });
      await page.route("**/api/v1/research-candidates/c1", route => {
        const body = candidate(withdrawn ? [] : ["reject_research_candidate"]);
        return route.fulfill({ json: body, headers: { ETag: `"${body.version}"` } });
      });
      await page.route("**/api/v1/research-candidates/c1/rejection", route => {
        writes.push(true);
        return route.fulfill({ json: candidate([]), headers: { ETag: '"2"' } });
      });
      await page.goto("about:blank");
      await page.goto(origin + "/admin/?as=analyst-reviewer#/work");
      await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("ready_for_decision");
      const longRow = page.locator('[id="research:c1"]');
      await longRow.waitFor();
      const opener = longRow.getByRole("button", { name: "開啟工作" });
      await opener.scrollIntoViewIfNeeded();
      const beforeLeaveScroll = await page.evaluate(() => window.scrollY);
      assert.ok(beforeLeaveScroll > 1000, "a 31-row list should need real scroll to reach row 21: " + beforeLeaveScroll);
      // Someone else resolves c1 (maker/checker elsewhere) before the user even clicks "open",
      // let alone "return" — the return's own GET will already reflect the exclusion.
      withdrawn = true;
      await opener.click();
      await page.waitForURL(/candidates\/c1$/);
      await page.getByRole("button", { name: "返回原工作清單", exact: true }).click();
      await page.waitForURL(/#\/work$/);
      await page.waitForFunction(() => document.activeElement !== document.body
        && Boolean(document.activeElement?.closest(".workbench")));
      const beforeReturn = await page.evaluate(() => {
        const node = document.activeElement;
        const rect = node.getBoundingClientRect();
        return { id: node.closest(".work-item")?.id ?? null, top: rect.top, bottom: rect.bottom, vh: window.innerHeight, scrollY: window.scrollY };
      });
      assert.ok(beforeReturn.id && beforeReturn.id !== "research:c1",
        "a row already excluded by the return's own read must not be the one that receives focus: " + JSON.stringify(beforeReturn));
      assert.ok(beforeReturn.bottom > 0 && beforeReturn.top < beforeReturn.vh,
        "a row excluded before the return's own read must still redirect focus into the viewport: " + JSON.stringify(beforeReturn));
      assert.ok(Math.abs(beforeReturn.scrollY - beforeLeaveScroll) < 2,
        "return must restore the exact scroll position the user left at, even when the initial restore never finds the saved row at all: "
        + JSON.stringify({ beforeLeaveScroll, beforeReturn }));
      assert.equal(await page.getByRole("combobox", { name: "顯示狀態" }).inputValue(), "ready_for_decision");
      assert.equal(await page.locator('[id="research:c1"]').count(), 0, "the excluded row must not be in the restored list at all");
      assert.equal(writes.length, 0, "no command was ever sent in this scenario");
      await page.keyboard.press("Tab");
      await page.waitForFunction(() => document.activeElement !== document.body);
      assert.ok(await page.evaluate(id => document.activeElement === document.querySelector(`[id="${id}"] h3 button`), beforeReturn.id),
        "the next Tab after this redirect must land inside that same redirected row's title button");
      await screenshot("return-waiting-person-before-return");
      await page.unroute("**/api/v1/work-items");
      await page.unroute("**/api/v1/research-candidates/c1");
      await page.unroute("**/api/v1/research-candidates/c1/rejection");
    }

    await page.close();
    console.log("Workbench verified", width, evidence);
  }
} finally {
  await browser?.close();
  server.kill();
}