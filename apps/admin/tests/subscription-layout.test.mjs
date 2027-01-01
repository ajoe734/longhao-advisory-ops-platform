// S04.1, S04.2 and S04.3 in Chrome at 1440x900 and 1280x800, zh-TW, from the built App.
// Run npm run build first. All answers are synthetic and nothing leaves the page.
// Set SUBSCRIPTION_SCREENSHOTS to a directory to keep the images.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dist = new URL("../dist/", import.meta.url);
const uid = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:20:00Z", end = "2099-01-20T01:02:00Z";
const [appId, contractId, otherId, customerId] = [uid(1), uid(12), uid(40), uid(5)];
const progress = {
  application_id: appId, application_version: 7, as_of: at, state: "review_in_progress", plan_id: "model_signal", plan_title: "模型訊號訂閱（合成）", policy_status: "TBD",
  relation: "parallel", billing_interval: "month", service_period: null, waiting_on: "company_acceptance", company_decision: null,
  other_contracts: [{ contract_id: otherId, state: "effective", service_codes: ["RESEARCH_ACCESS"], ends_at: end }],
  package_version_id: uid(6), package_sha256: null, fixed_total: { amount: "1200.00", currency: "TWD" }, shared_model_ref: null,
  portfolios: [{ portfolio_ref: "PORT-SYN-01", listing_version: 1, description_version: "desc-1", offer_version: "offer-1" }],
  preceding_contract_id: null, handoff_id: null, evaluation_version: 3, customer_signature: { state: "verified", at, id: uid(7) },
  checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" }, company_acceptance: "pending", contract_id: null, contract_state: null,
  effective_at: null, termination_effective_at: null, payment: { state: "received", id: uid(20) }, refund: null,
  entitlement: { state: "locked", active_ids: [] }, legendflow: { state: "pending", receipt: null }, can_withdraw: false,
};
const unavailable = {
  ...progress, state: "accepted", company_acceptance: "accepted", contract_id: contractId, contract_state: "effective", effective_at: at, waiting_on: "website",
  service_period: { starts_at: at, ends_at: end }, payment: { state: "confirmed", id: uid(20) }, entitlement: { state: "active", active_ids: [uid(31)] },
  legendflow: { state: "unknown", receipt: null, event_ref: "legendflow-activation:" + appId, submitted_at: at, last_checked_at: at, next_check_at: at,
    escalation_required_at: at, backfilled_at: null, retried_at: null },
};
const review = {
  id: appId, tenant_id: uid(4), version: 7, customer_id: customerId, package_version_id: uid(6), state: "review_in_progress", customer_signature_id: uid(7),
  kyc_status: "approved", kyc_submission_id: uid(8), suitability_status: "suitable", suitability_assessment_id: uid(9), business_clearance: "approved",
  business_clearance_id: uid(10), payment_status: "paid", payment_id: uid(20), company_accepted_at: null, contract_id: null, decisions: [],
};
const contract = {
  id: contractId, tenant_id: uid(4), version: 2, created_at: at, updated_at: at, customer_id: customerId, application_id: appId,
  allowed_actions: ["create_contract_amendment", "terminate_contract"], package_version_id: uid(6), state: "effective", customer_signed_at: at,
  company_accepted_at: at, effective_at: at, service_starts_at: at, service_ends_at: end, terminated_at: null, termination_requested_at: null,
  termination_effective_at: null, preceding_contract_id: null,
  service_selections: [{ service_code: "MODEL_SIGNAL", offer_version: "offer-1", quantity: 1, billing_interval: "month",
    quoted_price: { currency: "TWD", amount: "1200.00" }, tax_mapping_version: "tax-2026" }],
  services: [{ contract_service_id: uid(13), service_code: "MODEL_SIGNAL", service_period_start: at, service_period_end: end,
    untaxed_service_amount: { amount: "1200.00", currency: "TWD" }, status: "active" }],
};
const entitlement = (n, contract_id, service_code) => ({
  id: uid(n), contract_id, service_code, state: "active", version: 1, tenant_id: uid(4), customer_id: customerId, created_at: at, updated_at: at,
  allowed_actions: [], valid_from: at, valid_until: end, last_decision_id: uid(14), restriction_codes: [],
});
const identities = [["company-acceptor", "公司承接人（合成）", "company_acceptor"], ["contract-operator", "契約營運（合成）", "contract_operator"]]
  .map(([key, label, role], i) => ({ key, label, actor_id: uid(90 + i), actor_type: "human", roles: [role], group: "合成", authorization: "synthetic-" + key }));

function answer(path, current) {
  switch (path) {
    case "/health/ready": return { status: "ready", modules: ["M01", "M02"].map((module_id) => ({ module_id, status: "loaded" })) };
    case "/internal/platform/dev-identities": return { items: identities };
    case "/api/v1/subscriptions/applications": return {
      items: [1, 2, 3].map((n) => ({ application_id: uid(n), application_version: 7, state: "review_in_progress", customer_id: customerId, plan_title: "模型訊號訂閱（合成）",
        relation: "parallel", waiting_on: "company_acceptance", service_period: null, view: "company", created_at: at, updated_at: at })),
      counts: { company: 3, external: 1, customer: 2, review: 0, technical: 1, upcoming: 0, settled: 4 }, as_of: at, next_cursor: null,
    };
    case `/api/v1/subscriptions/applications/${appId}`: return current;
    case `/api/v1/applications/${appId}/company-acceptance`: return review;
    case `/api/v1/contracts/${contractId}`: return contract;
    case `/api/v1/customers/${customerId}/entitlements`: return { next_cursor: null, as_of: at,
      items: [entitlement(31, contractId, "MODEL_SIGNAL"), entitlement(32, otherId, "RESEARCH_ACCESS")] };
    default: return { items: [] };
  }
}

for (const [width, height] of [[1440, 900], [1280, 800]]) {
  test(`case matrix, decision drawer and change drawer stay readable and keyboard operable at ${width}x${height}`, {
    // The hosted job runs it at the candidate SHA. A development VM reports a skip, not a pass.
    skip: process.env.GITHUB_ACTIONS || process.env.SUBSCRIPTION_SCREENSHOTS ? false : "needs hosted Chrome", timeout: 120_000,
  }, async (t) => {
    const { chromium } = await import("playwright");
    const browser = await chromium.launch({ headless: true, channel: "chrome" });
    t.after(() => browser.close());
    const failures = [];
    const visit = async (as, route, current = progress, rightsAvailable = () => true, contractView = contract) => {
      const page = await browser.newPage({ viewport: { width, height }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
      const posts = [];
      page.on("pageerror", (error) => failures.push(String(error)));
      await page.route("**/*", (request_) => {
        const request = request_.request();
        const { pathname } = new URL(request.url());
        if (pathname === "/admin/") return request_.fulfill({ contentType: "text/html", body: readFileSync(new URL("index.html", dist), "utf8") });
        if (pathname.startsWith("/admin/")) return request_.fulfill({ path: fileURLToPath(new URL(pathname.slice("/admin/".length), dist)) });
        if (request.method() === "POST") {
          posts.push({ pathname, body: request.postDataJSON(), key: request.headers()["idempotency-key"] });
          return request_.abort("connectionreset");
        }
        if (pathname === `/api/v1/customers/${customerId}/entitlements` && !rightsAvailable()) {
          return request_.fulfill({ status: 503, json: {
            status: 503, code: "rights_unavailable", correlation_id: uid(81), retryable: true, detail: "權益來源暫時無法查詢",
          } });
        }
        const body = pathname === `/api/v1/contracts/${contractId}` ? contractView : answer(pathname, current);
        return request_.fulfill({ json: body, headers: body.version ? { ETag: `"${body.version}"` } : {} });
      });
      await page.goto(`https://synthetic.invalid/admin/?as=${as}#${route}`);
      return { page, posts };
    };
    // ci.yml verifies UX5_SHA against the checkout and retains pair/*/work-*.png.
    // Keep these synthetic layout images separate from the workbench receipts.
    const hosted = process.env.GITHUB_ACTIONS && process.env.UX5_SHA && !process.env.SUBSCRIPTION_SCREENSHOTS;
    const screenshots = hosted
      ? join(process.env.RUNNER_TEMP, "ux5", "pair", "subscription-layout")
      : process.env.SUBSCRIPTION_SCREENSHOTS;
    const check = async (page, name) => {
      const size = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
      t.diagnostic(`${name} ${width}x${height} page ${size.join("/")}`);
      assert.ok(size[0] <= size[1], `${name} must not scroll the page sideways: ${size}`);
      if (screenshots) {
        const file = `${hosted ? "work-" : ""}${name}-${width}.png`;
        await page.screenshot({ path: join(screenshots, file) });
      }
    };
    const drawerFits = async (dialog) => {
      const box = await dialog.boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= width + 1 && box.y >= 0 && box.height <= height + 1, JSON.stringify(box));
      const wide = await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth ? [] : [`${node.scrollWidth}/${node.clientWidth}`, ...[...node.querySelectorAll("*")]
        .filter((item) => item.getBoundingClientRect().right > node.getBoundingClientRect().left + node.clientWidth)
        .map((item) => item.tagName + ":" + item.textContent.slice(0, 30))]);
      assert.deepEqual(wide, [], "the drawer must not scroll sideways");
      assert.ok(await dialog.evaluate((node) => node.contains(document.activeElement)), "focus belongs in the drawer");
    };

    // List, then the case, with the keyboard only.
    const { page, posts } = await visit("company-acceptor", "/applications?view=company");
    await page.getByRole("region", { name: "申辦案件清單" }).waitFor();
    assert.equal(await page.locator('.case-views [aria-current="page"]').textContent(), "待公司決定（3）");
    await check(page, "S04.1-list");
    await page.getByRole("link", { name: appId }).focus();
    await page.keyboard.press("Enter");
    const matrix = page.getByRole("table", { name: /條件矩陣/ });
    await matrix.waitFor();
    assert.equal(await matrix.getByRole("columnheader").count(), 5);
    assert.equal(await matrix.locator("tbody tr").count(), 9);
    await check(page, "S04.1");

    // S04.2: modal, focus stays inside, a lost answer keeps the draft and blocks a second decision.
    const opener = page.getByRole("button", { name: "處理公司承接決定" });
    await opener.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "公司承接／退回／不承接決定" });
    await dialog.waitFor();
    await drawerFits(dialog);
    await dialog.getByLabel("退回補正").check();
    await dialog.getByLabel("方案或契約條款").check();
    await dialog.getByLabel("理由代碼").fill("TERMS_REVIEW");
    await dialog.getByText("本次申辦需要補正：方案或契約條款。").waitFor();
    await drawerFits(dialog);
    await check(page, "S04.2");
    await dialog.getByRole("button", { name: "退回補正" }).press("Enter");
    await dialog.getByText("決策結果未知，勿重送。").waitFor();
    assert.equal(posts.length, 1);
    assert.deepEqual(posts[0].body.correction_items, ["contract_terms"]);
    assert.ok(await dialog.getByRole("button", { name: "退回補正" }).isDisabled());
    assert.equal(await dialog.getByLabel("理由代碼").inputValue(), "TERMS_REVIEW");
    await check(page, "S04.2-unknown");
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    assert.ok(await opener.evaluate((node) => node === document.activeElement), "focus returns to where the drawer was opened");

    // An operator may route the pending case but cannot decide it.
    const operator = await visit("contract-operator", "/applications/" + appId);
    await operator.page.getByRole("button", { name: "處理公司承接決定" }).click();
    const denied = operator.page.getByRole("dialog", { name: "公司承接／退回／不承接決定" });
    await denied.getByRole("heading", { name: "待授權承接人處理" }).waitFor();
    assert.equal(await denied.getByRole("radio").count(), 0);
    assert.equal(await denied.getByRole("button", { name: /確認承接|退回補正|不承接/ }).count(), 0);
    await drawerFits(denied);
    await check(operator.page, "S04.2-denied");
    assert.deepEqual(operator.posts, []);
    const transfer = denied.getByRole("button", { name: "轉授權角色接手" });
    const writes = [];
    let receipt;
    await operator.page.route("**/company-acceptance/transfers", route => {
      const request = route.request();
      writes.push(request.headers());
      const status = [403, 412, 503][writes.length - 1];
      receipt = { transfer_id: request.postDataJSON().transfer_id, application_id: appId,
        application_version: 7, transferred_by: uid(91), assignee_id: uid(90) };
      return route.fulfill({ status, json: { status, code: "transfer_error", detail: "合成錯誤" } });
    });
    for (const message of ["轉派遭拒", "申辦內容已改變"]) {
      await transfer.press("Enter");
      await denied.getByText(message, { exact: false }).waitFor();
      assert.equal(await transfer.count(), 0);
      await denied.getByRole("button", { name: "重載版本" }).click();
    }
    await transfer.press("Enter");
    await denied.getByText(/轉派結果未知/).waitFor();
    assert.equal(await transfer.count(), 0);
    await operator.page.route(url => url.pathname === `/api/v1/applications/${appId}/company-acceptance`
      && url.searchParams.get("transfer_id") === receipt.transfer_id, route =>
      route.fulfill({ json: { ...review, transfer: receipt }, headers: { ETag: '"7"' } }));
    await denied.getByRole("button", { name: "查詢原筆轉派" }).click();
    await denied.getByText(/已轉派授權承接人/).waitFor();
    assert.equal(writes.length, 3);
    assert.ok(writes.every(headers => headers["if-match"] === '"7"' && headers["idempotency-key"]));
    assert.deepEqual(operator.posts, []);
    await drawerFits(denied);
    await operator.page.close();

    for (const offline of [false, true]) {
      const attempt = await visit("contract-operator", "/applications/" + appId);
      let original;
      let count = 0;
      await attempt.page.route("**/company-acceptance/transfers", route => {
        count++;
        original = { ...receipt, transfer_id: route.request().postDataJSON().transfer_id };
        return offline ? route.abort("connectionreset") : route.fulfill({ json: original });
      });
      await attempt.page.getByRole("button", { name: "處理公司承接決定" }).click();
      await attempt.page.getByRole("button", { name: "轉授權角色接手" }).click();
      if (offline) {
        await attempt.page.getByText(/轉派結果未知/).waitFor();
        await attempt.page.route(url => url.searchParams.get("transfer_id") === original.transfer_id, route =>
          route.fulfill({ json: { ...review, transfer: original }, headers: { ETag: '"7"' } }));
        await attempt.page.getByRole("button", { name: "查詢原筆轉派" }).click();
      }
      await attempt.page.getByText(/已轉派授權承接人/).waitFor();
      assert.equal(count, 1);
      assert.equal(await attempt.page.getByRole("radio").count(), 0);
      await attempt.page.close();
    }

    // S04.1 with the entitlement active but the website unconfirmed.
    const waiting = await visit("contract-operator", "/applications/" + appId, unavailable);
    await waiting.page.getByText("內部權益有效，網站可用性待確認。").waitFor();
    assert.equal(await waiting.page.getByRole("button", { name: "恢復原開通事件" }).count(), 1);
    await check(waiting.page, "S04.1-website-unknown");

    // A paid term can be declined only when the current server action permits it.
    for (const permitted of [false, true]) {
      const view = {
        ...contract,
        allowed_actions: permitted ? [...contract.allowed_actions, "record_renewal_instruction"] : contract.allowed_actions,
        services: contract.services.map(row => ({ ...row, auto_renew: true, renewal_instruction: "authorized", can_authorize_renewal: false })),
      };
      const instruction = await visit("contract-operator", "/contracts/" + contractId, unavailable, () => true, view);
      const trigger = instruction.page.getByRole("button", { name: "契約變更、續期與終止", exact: true });
      await trigger.and(instruction.page.locator("button:enabled")).press("Enter");
      const panel = instruction.page.getByRole("dialog", { name: "契約變更、續期與終止影響" });
      await panel.getByLabel("自動續訂意願", { exact: true }).check();
      const decline = panel.getByLabel("明示不續約／取消自動續訂");
      assert.equal(await decline.isEnabled(), permitted);
      assert.ok(await panel.getByLabel("授權自動續訂", { exact: true }).isDisabled());
      if (permitted) await decline.check();
      else await panel.getByText(/目前無法代登/).waitFor();
      assert.ok(await panel.getByRole("button", { name: "登錄續訂意願" }).isDisabled());
      await drawerFits(panel);
      await check(instruction.page, permitted ? "S04.3-instruction" : "S04.3-instruction-denied");
      assert.deepEqual(instruction.posts, []);
      await instruction.page.close();
    }

    // S04.3: dates in Taipei time, overlap is named and blocked, the other contract stays visible.
    let rightsAvailable = false;
    const change = await visit("contract-operator", "/contracts/" + contractId, unavailable, () => rightsAvailable);
    // The trigger is already rendered while the contract GET is pending.
    const changeOpener = change.page.getByRole("button", { name: "契約變更、續期與終止", exact: true });
    await changeOpener.and(change.page.locator("button:enabled")).press("Enter");
    const drawer = change.page.getByRole("dialog", { name: "契約變更、續期與終止影響" });
    await drawer.waitFor();
    await drawer.getByText(/目前無法確認本契約與其他契約的權益。rights_unavailable/).waitFor();
    assert.doesNotMatch(await drawer.innerText(), /沒有權益紀錄|沒有其他有效契約權益/);
    await check(change.page, "S04.3-rights-unavailable");
    rightsAvailable = true;
    await drawer.getByRole("button", { name: "重新查詢權益" }).click();
    await drawer.getByRole("listitem").filter({ hasText: "MODEL_SIGNAL" }).waitFor();
    await drawer.getByRole("listitem").filter({ hasText: otherId }).filter({ hasText: "RESEARCH_ACCESS" }).waitFor();
    assert.deepEqual(change.posts, []);
    await drawer.getByLabel("新期間起始").fill("2099-01-10T09:02");
    await drawer.getByText("與目前期間重疊 10.0 天，會重複收費").waitFor();
    assert.ok(await drawer.getByRole("button", { name: "確認變更" }).isDisabled());
    await drawerFits(drawer);
    await check(change.page, "S04.3");
    await drawer.getByLabel("單約終止").check();
    await drawer.getByText("權益於生效時間截止，不等退款完成").waitFor();
    await drawerFits(drawer);
    await check(change.page, "S04.3-termination");
    assert.equal(change.posts.length, 0);
    const exact = width === 1440;
    if (exact) {
      await drawer.getByLabel("貼上原通知時間").check();
      await drawer.getByLabel("原通知要求財會評估退款").uncheck();
    }
    await drawer.getByLabel("客戶請求收到時間").fill(exact ? "2026-12-12T10:20:17.123456+08:00" : "2026-12-12T10:20");
    await drawer.getByLabel("契約核定終止生效時間").fill(exact ? "2026-12-21T06:00:00Z" : "2026-12-21T14:00");
    await drawer.getByLabel("原因代碼").fill("customer_request");
    await drawer.getByLabel("終止通知證據 ID").fill(uid(61));
    await drawerFits(drawer);
    change.page.once("dialog", confirmation => confirmation.accept());
    const submit = drawer.getByRole("button", { name: "登記終止生效" });
    await submit.click();
    await drawer.getByText("結果尚未確認", { exact: false }).waitFor();
    assert.ok(await submit.isDisabled());
    assert.equal(change.posts[0].pathname, `/api/v1/contracts/${contractId}/termination`);
    assert.equal(change.posts[0].body.customer_request_evidence_id, uid(61));
    assert.equal(change.posts[0].body.requested_at, exact ? "2026-12-12T02:20:17.123456Z" : "2026-12-12T02:20:00.000Z");
    assert.equal(change.posts[0].body.refund_evaluation_required, !exact);
    await drawer.getByRole("button", { name: "查詢原筆" }).focus();
    await drawerFits(drawer);
    await check(change.page, "S04.3-unknown");
    await change.page.reload();
    await change.page.getByRole("button", { name: "契約變更、續期與終止", exact: true }).click();
    await drawer.getByText("結果尚未確認", { exact: false }).waitFor();
    assert.ok(await drawer.getByRole("button", { name: "接續目前期間" }).isDisabled());
    assert.equal(change.posts.length, 1);

    // The server has now located the lost write. Only an explicit lookup with
    // the original key gets a receipt. Digests are M02 canonical_hash results.
    const [original] = change.posts;
    const when = original.body.effective_at;
    const lookup = [];
    await change.page.route("**/api/v1/contracts/" + contractId, route => {
      const headers = route.request().headers();
      lookup.push([route.request().method(), headers["x-contract-change-operation"], headers["x-contract-change-key"]]);
      return route.fulfill({ headers: { ETag: '"3"' }, json: {
        ...contract, version: 3, state: "terminated", terminated_at: when, termination_effective_at: when,
        termination_requested_at: original.body.requested_at, allowed_actions: [],
        services: contract.services.map(row => ({ ...row, status: "revoked" })),
        change_receipt: { operation: "terminate_contract", key: original.key, actor_id: uid(91), contract_version: 3,
          request_sha256: exact ? "90e201b015e65c6a033c76ae93fd04b02d82e0642cd69b19629f45d875c1e954"
            : "481cbf56cc4b694bbbc1484e2457d697fc25cdb023fbec9635cd07b80a48186e" },
      } });
    });
    await change.page.route("**/api/v1/subscriptions/applications/" + appId, route => route.fulfill({ json: {
      ...unavailable, contract_state: "terminated", termination_effective_at: when,
      refund: exact ? null : { state: "review_pending", id: null, confirmed_at: null },
    } }));
    await change.page.route("**/api/v1/customers/" + customerId + "/entitlements", route => route.fulfill({ json: {
      next_cursor: null, as_of: when, items: [{ ...entitlement(31, contractId, "MODEL_SIGNAL"), state: "revoked" },
        entitlement(32, otherId, "RESEARCH_ACCESS")],
    } }));
    await drawer.getByRole("button", { name: "查詢原筆" }).press("Enter");
    await drawer.getByText(/已核對原操作回執，終止通知已登記/).waitFor();
    assert.deepEqual(lookup, [["GET", "terminate_contract", original.key]]);
    await drawer.getByText(exact ? /無退款案件/ : /退款待查，不影響終止日期/).waitFor();
    await drawer.getByRole("listitem").filter({ hasText: /MODEL_SIGNAL・已失效/ }).waitFor();
    await drawer.getByRole("listitem").filter({ hasText: otherId }).waitFor();
    assert.equal(change.posts.length, 1);
    await drawerFits(drawer);
    await check(change.page, "S04.3-recovered");
    assert.deepEqual(failures, []);
  });
}
