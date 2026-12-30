import assert from "node:assert/strict";
import test from "node:test";
import {
  button, candidate, contract, customer, mount, noMatch, other, path, receipt, record, saved, until, view,
} from "../../../apps/admin/tests/matching-host.mjs";

const facts = drawer => Object.fromEntries([...drawer.querySelectorAll("dt")]
  .map(node => [node.textContent, node.nextElementSibling.textContent]));

test("the drawer shows when the Profile changed, how long it is valid and what waits for the customer", async t => {
  const correction = { id: contract, status: "sent", requested_fields: ["risk_tolerance"],
    requested_at: "2026-12-11T02:20:00Z", last_reply_at: null, related: true };
  const ui = await mount(t, ({ url }) => Response.json(url.includes("/clarification")
    ? { ...record, progress: "waiting_customer", website_corrections: [correction], judgements: [saved] } : noMatch));
  const drawer = await ui.open();
  const shown = facts(drawer);
  assert.match(shown["Profile 更新時點"], /2026\/12\/10.*10:20:00/);
  assert.match(shown["資料有效期限"], /2027\/6\/10.*10:20:00/);
  assert.match(shown["網站更正案與最後回覆"], new RegExp(`${contract}.*risk_tolerance.*客戶尚未回覆`));
  assert.match(shown["專業判斷結論"], /第 4 次評估 · 可解釋.*合成說明內容/);
  assert.match(drawer.textContent, /等待客戶 · 等待客戶在網站更正。客戶回覆後會回到本案/);
  // Once for the page and once, afresh, for the opened drawer.
  assert.deepEqual(ui.requests.map(row => row.url), ["", "/clarification", "/clarification"].map(end => path(customer) + end));
});

for (const [progress, shown, silent] of [
  ["correction_pending", /待建立更正案 · 尚未向客戶提出更正。客戶作業員的「我的工作」已列出此案/, /等待客戶在網站更正/],
  ["correction_unverified", /更正案待確認 · 目前無法確認是否已向客戶提出更正/, /等待客戶在網站更正/],
  ["customer_replied", /已回覆待重評 · 客戶已在網站回覆，本次評估尚未使用新答案/, /等待客戶在網站更正|尚未回覆/],
]) {
  test(`${progress} never reads as waiting for the customer`, async t => {
    const replied = { id: contract, status: "sent", requested_fields: ["attachments"],
      requested_at: "2026-12-11T02:20:00Z", last_reply_at: "2026-12-11T05:20:00Z", related: false };
    const ui = await mount(t, ({ url }) => Response.json(url.includes("/clarification")
      ? { ...record, progress, website_corrections: progress === "correction_unverified" ? null : [replied] } : noMatch));
    const drawer = await ui.open();
    assert.match(drawer.textContent, shown);
    assert.doesNotMatch(drawer.textContent, silent);
    if (progress !== "correction_unverified") {
      assert.match(facts(drawer)["網站更正案與最後回覆"], /attachments.*最後回覆.*與本次評估無關/);
    }
  });
}

test("the page and the drawer put the customer's answer next to the requirement, for the run on screen", async t => {
  const profile = { assessed_at: "2026-12-10T02:20:00Z", risk_tolerance: "medium", horizon_months: 3, liquidity_need: null,
    preferred_risk: "low", allowed_risks: ["low", "moderate"], restricted_markets: ["US"], denied_services: null };
  const run = version => ({ evaluation_version: version, state: "no_match", rule_version: "rule-8", evaluated_at: view.evaluated_at });
  const now = { ...noMatch, history: [run(4), run(3)],
    candidates: [{ ...candidate, state: "excluded", reason: "horizon_too_short" }] };
  const needs = months => [{ portfolio_ref: "synthetic-a", min_horizon_months: months, liquidity_needs: ["low", "medium"] }];
  const ui = await mount(t, ({ url }) => {
    const old = url.endsWith("=3");
    if (!url.includes("/clarification")) return Response.json(old ? { ...now, ...run(3) } : now);
    return Response.json({ ...record, evaluation_version: old ? 3 : 4, requirements: needs(old ? 12 : 9),
      customer_profile: { ...profile, horizon_months: old ? 3 : 8 } });
  });
  const section = () => ui.panel().querySelector('[aria-labelledby="evaluation-facts-title"]');
  await until(() => section().querySelector("dl"));
  assert.equal(facts(section())["客戶答案・投資期限"], "8 個月");
  assert.equal(facts(section())["客戶答案・風險承受"], "中");
  assert.equal(facts(section())["客戶答案・流動需求"], "尚未回答", "a missing answer has no default");
  assert.match(facts(section())["客戶答案・偏好風險"], /低。只用來排序已合資格的組合/);
  assert.equal(facts(section())["核定可承受風險"], "低、中");
  assert.match(facts(section())["市場限制"], /US。硬性限制不受偏好影響/);
  const paired = /投資期限：要求 至少 9 個月／客戶 8 個月流動需求：要求 低、中／客戶 尚未回答/;
  assert.match(section().querySelector("li").textContent, paired);
  const drawer = await ui.open();
  await until(() => paired.test(drawer.querySelector("tbody").textContent));
  assert.match(facts(drawer)["對客處理說明"], /核定模板待核定（TBD）.*可說明目前無可提供的合適組合.*請勿提供規則代碼/);
  button(drawer, "關閉").click();
  await until(() => !ui.dialog());

  button(ui.panel(), /^第 3 次/).click();
  const original = /投資期限：要求 至少 12 個月／客戶 3 個月/;
  await until(() => original.test(section()?.textContent));
  const old = await ui.open();
  await until(() => original.test(old.querySelector("tbody").textContent));
});

test("a run saved without the answers says so, and a newer or failed record is never shown as this run", async t => {
  let answer = { ...record, requirements: [{ portfolio_ref: "synthetic-a", min_horizon_months: 12, liquidity_needs: null }] };
  const ui = await mount(t, ({ url }) => url.includes("/clarification") && !answer ? new Response(null, { status: 503 })
    : Response.json(url.includes("/clarification") ? answer : noMatch));
  const shown = text => until(() => text.test(ui.panel().textContent));
  await shown(/該次評估未保存客戶答案，不能推定風險或期限/);
  assert.match(ui.panel().textContent, /要求 至少 12 個月／客戶 該次評估未保存/);
  answer = { ...answer, evaluation_version: 5 };
  button(ui.panel(), "重新整理").click();
  await shown(/匹配資料已更新，請重新整理後再核對/);
  assert.doesNotMatch(ui.panel().textContent, /至少 12 個月/);
  answer = null;
  button(ui.panel(), "重新整理").click();
  await shown(/暫時無法取得客戶答案與模型要求.*503/);
  assert.match(ui.panel().textContent, /profile-6.*合成模型甲/);
  answer = { ...record, customer_profile: { horizon_months: 3 } };
  button(ui.panel(), "重新載入").click();
  await until(() => ui.requests.length === 7);
  await shown(/暫時無法取得客戶答案與模型要求/);
});

test("a rule conflict offers a rule review and never a way to pass one customer", async t => {
  const ui = await mount(t, ({ url }) => Response.json(url.includes("/clarification")
    ? { ...record, progress: "rule_conflict", judgements: [saved] } : noMatch));
  const drawer = await ui.open();
  assert.match(drawer.textContent, /判斷與規則衝突 · 專業說明不足以滿足硬性限制，規則結果不變/);
  assert.deepEqual([...drawer.querySelector("select").options].map(row => row.textContent),
    ["請選擇", "可解釋", "需客戶更正原答案", "確認無可提供方案", "資料傳輸失敗，不是無匹配", "提出產品或規則檢討"]);
  assert.doesNotMatch(drawer.textContent, /人工通過|強制/);
});

test("confirming No Match sends one exact command and reads the evaluation again", async t => {
  const ui = await mount(t, ({ url, method }) => method === "POST"
    ? receipt({ ...record, version: 12, progress: "no_match_confirmed" })
    : Response.json(url.includes("/clarification") ? record : noMatch));
  const submit = await ui.judge("confirm_no_match", "  合成專業理由 ");
  assert.equal(submit.textContent, "確認無可提供方案");
  submit.click();
  submit.click();
  await until(() => ui.panel().textContent.includes("已保存：確認無可提供方案。規則結果與契約不變。"));
  const [post, ...more] = ui.posts();
  assert.equal(more.length, 0);
  assert.equal(post.url, path(customer) + "/clarification");
  assert.equal(post.headers.get("If-Match"), '"11"');
  assert.deepEqual(JSON.parse(post.body), { action: "confirm_no_match", reason: "合成專業理由" });
  assert.equal(ui.window.sessionStorage.length, 0);
  assert.equal((await ui.open()).querySelector("textarea").value, "");
});

test("a refused judgement keeps the unsent text, and another customer never receives it", async t => {
  const ui = await mount(t, ({ url, method }) => method === "POST"
    ? Response.json({ code: "matching_judgement_unavailable", detail: "合成拒絕" }, { status: 409 })
    : Response.json(url.includes("/clarification") ? { ...record, customer_id: url.split("/")[4] }
      : url === path(other) ? { ...noMatch, profile_version: "other-profile" } : noMatch));
  (await ui.judge("explain", "尚未送出的說明")).click();
  await until(() => ui.panel().querySelector('[role="alert"], .error'));
  const drawer = await ui.open();
  assert.equal(drawer.querySelector("textarea").value, "尚未送出的說明");
  assert.equal(drawer.querySelector("select").value, "explain");
  button(drawer, "關閉").click();
  await until(() => !ui.dialog());
  ui.fill(ui.panel().querySelector("input"), other);
  button(ui.panel(), "查詢").click();
  await until(() => ui.panel().textContent.includes("other-profile"));
  assert.equal((await ui.open()).querySelector("textarea").value, "");
});

test("an unknown judgement is checked first and replayed with its original key and body", async t => {
  const ui = await mount(t, ({ url, method }) => {
    if (method === "POST") return ui.posts().length === 1 ? new Response(null, { status: 503 }) : receipt(record, "true");
    return Response.json(url.includes("/clarification") ? record : noMatch);
  });
  (await ui.judge("report_source_failure", "合成傳輸失敗")).click();
  await until(() => button(ui.panel(), "查詢原筆"));
  assert.match(ui.panel().textContent, /結果未知.*資料傳輸失敗，不是無匹配送出時為版本 11/);
  button(ui.panel(), "查詢原筆").click();
  await until(() => button(ui.panel(), "以原鍵重播"));
  const locked = await ui.open();
  assert.equal(locked.querySelector("form"), null, "no second judgement while the first is unknown");
  button(locked, "關閉").click();
  await until(() => !ui.dialog());
  button(ui.panel(), "以原鍵重播").click();
  await until(() => ui.posts().length === 2 && ui.panel().textContent.includes("已保存："));
  const [first, second] = ui.posts();
  assert.equal(second.url, first.url);
  assert.equal(second.body, first.body);
  for (const name of ["Idempotency-Key", "If-Match"]) assert.equal(second.headers.get(name), first.headers.get(name));
});

for (const [label, action, wrong] of [
  ["判斷評次不符", "confirm_no_match", { evaluation_version: 5 }],
  ["釐清評次不符", "request_clarification", { evaluation_version: 5 }],
  ["釐清評估不符", "request_clarification", { assessment_ref: other }],
  ["未登記釐清", "request_clarification", { clarification_requested: false }],
]) {
  test(`原筆收據：${label} 的 200 不解鎖，核對原鍵及評次後才能清除`, async t => {
    const judgement = action === "confirm_no_match";
    const body = judgement ? { action, reason: "合成不合適依據" } : { action };
    const updated = { ...noMatch, version: 12, clarification_requested: !judgement };
    const decision = { ...record, version: 12, progress: "no_match_confirmed", judgements: [{ ...saved, ...body }] };
    const confirmed = judgement ? decision : updated;
    let writes = 0;
    const ui = await mount(t, ({ method, url }) => {
      if (method === "POST") {
        writes++;
        return receipt(writes < 3 ? { ...confirmed, ...wrong } : confirmed, String(writes > 1));
      }
      if (url.endsWith("/clarification")) return Response.json(writes && judgement ? decision : { ...record, version: writes ? 12 : 11 });
      return Response.json(writes ? updated : noMatch);
    });
    if (judgement) (await ui.judge(action, body.reason)).click();
    else button(ui.panel(), "請求釐清").click();
    for (const count of [1, 2]) {
      await until(() => writes === count && (ui.window.sessionStorage.length === 0 ||
        (button(ui.panel(), "查詢原筆") && !button(ui.panel(), "以原鍵重播"))));
      assert.equal(ui.window.sessionStorage.length, 1, "錯誤收據不得清除原鍵");
      assert.ok(ui.panel().textContent.includes(ui.posts()[0].headers.get("Idempotency-Key")));
      assert.doesNotMatch(ui.panel().textContent, /已保存|已登記釐清/);
      button(ui.panel(), "查詢原筆").click();
      await until(() => button(ui.panel(), "以原鍵重播"));
      assert.ok(button(ui.panel(), "請求釐清").disabled);
      assert.equal(ui.posts().length, count);
      button(ui.panel(), "以原鍵重播").click();
    }
    // The GET before replay can already show the clarification. It cannot prove this command succeeded.
    await until(() => writes === 3 && !button(ui.panel(), "以原鍵重播") &&
      ui.panel().textContent.includes(judgement ? "已保存：確認無可提供方案" : "已登記釐清"));
    assert.equal(ui.window.sessionStorage.length, 0);
    const key = ui.posts()[0].headers.get("Idempotency-Key");
    assert.ok(key);
    assert.deepEqual(ui.posts().map(row => [row.url, row.headers.get("Idempotency-Key"),
      row.headers.get("If-Match"), JSON.parse(row.body)]),
      Array(3).fill([path(customer) + (judgement ? "/clarification" : "/evaluations"), key, '"11"', body]));
  });
}

test("an unavailable record hides nothing else, and stale data closes the form", async t => {
  let current = null;
  const ui = await mount(t, ({ url }) => url.includes("/clarification")
    ? current ? Response.json(current) : new Response(null, { status: 503 }) : Response.json(noMatch));
  const drawer = await ui.open();
  assert.match(drawer.textContent, /暫時無法取得更正案與專業判斷.*503/);
  assert.match(facts(drawer)["Profile 版本"], /profile-6/);
  assert.equal(facts(drawer)["網站更正案與最後回覆"], "尚未取得");
  current = { ...record, version: 12 };
  button(drawer, "重新載入").click();
  await until(() => drawer.textContent.includes("匹配資料已更新，請關閉後重新整理"));
  assert.equal(drawer.querySelector("form"), null);
});

test("403 on the record removes the whole result, on the page and in the drawer", async t => {
  const gone = async ui => {
    await until(() => ui.panel().querySelector('[data-state="denied"]'));
    assert.equal(ui.dialog(), null);
    assert.doesNotMatch(ui.document.body.textContent, /profile-6|合成模型甲/);
  };
  await gone(await mount(t, ({ url }) => url.includes("/clarification")
    ? new Response(null, { status: 403 }) : Response.json(noMatch)));
  let refused = false;
  const ui = await mount(t, ({ url }) => !url.includes("/clarification") ? Response.json(noMatch)
    : refused ? new Response(null, { status: 403 }) : Response.json(record));
  await ui.open();
  assert.match(ui.document.body.textContent, /profile-6/);
  button(ui.dialog(), "關閉").click();
  await until(() => !ui.dialog());
  refused = true;
  button(ui.panel(), "檢視評估依據").click();
  await gone(ui);
});

test("available services are filtered on request, and the member still decides", async t => {
  const offer = { offer_version: "fixed-1", service_name: "合成方案", term_months: 12, amount: "100.00",
    currency: "TWD", billing_interval: "year" };
  const eligible = { ...candidate, portfolio_ref: "synthetic-c", name: "合成模型丙", state: "eligible",
    reason: "meets_versioned_rules", sale_status: "available", offer };
  const ui = await mount(t, () => Response.json({ ...view, state: "eligible", reason: "eligible_listings",
    candidates: [eligible, ...view.candidates] }));
  const names = () => [...ui.panel().querySelectorAll("tbody strong")].map(node => node.textContent);
  assert.equal(names().length, 3);
  button(ui.panel(), "查看可申辦服務").click();
  await until(() => names().length === 1);
  assert.deepEqual(names(), ["合成模型丙"]);
  assert.match(ui.panel().textContent, /最終選擇由會員在網站決定，選擇時會再次驗證/);
});

test("a pause, unknown sale and missing sale data preserve the assessment but cannot be offered", async t => {
  const offer = { offer_version: "fixed-1", service_name: "合成方案", term_months: 12, amount: "100.00",
    currency: "TWD", billing_interval: "year" };
  const eligible = { ...candidate, state: "eligible", reason: "meets_versioned_rules", offer };
  const paused = { ...eligible, sale_status: "unavailable" };
  const other = { ...eligible, portfolio_ref: "synthetic-c", name: "合成模型丙", sale_status: "available" };
  const current = { ...view, state: "eligible", reason: "eligible_listings" };
  const mountRows = candidates => mount(t, ({ url }) => Response.json(
    url.endsWith("/clarification") ? record : { ...current, candidates }));
  const ui = await mountRows([paused, other]);
  const table = () => ui.panel().querySelector("table").textContent;
  const all = table();
  assert.match(all, /合成模型甲.*符合資格.*目前不可訂閱.*合成模型丙/);
  button(ui.panel(), "查看可申辦服務").click();
  await until(() => !table().includes("合成模型甲"));
  assert.match(table(), /合成模型丙/);
  const filtered = table();
  const drawer = await ui.open();
  assert.match(drawer.querySelector("table").textContent, /合成模型甲.*合成模型丙/);
  assert.ok(button(drawer, "重新評估").disabled);
  button(drawer, "關閉").click();
  await until(() => !ui.dialog());
  assert.equal(table(), filtered);
  button(ui.panel(), "顯示全部組合").click();
  await until(() => button(ui.panel(), "查看可申辦服務"));
  assert.equal(table(), all);
  for (const row of [paused, { ...eligible, sale_status: "unknown" }, eligible]) {
    const single = await mountRows([row]);
    assert.equal(single.panel().querySelector("h4[aria-live]").textContent, "符合資格");
    assert.match(single.panel().querySelector("table").textContent, row === paused ? /目前不可訂閱/ : /可售狀態待確認/);
    assert.equal(button(single.panel(), "查看可申辦服務"), undefined);
    assert.equal(single.posts().length, 0);
  }
  assert.equal(ui.posts().length, 0);
});

test("a handling is proposed for one contract and does not change it", async t => {
  const run = (evaluation_version, state) => ({ evaluation_version, state, rule_version: "rule-8", evaluated_at: view.evaluated_at });
  const basis = version => ({ ...run(version, "eligible"), reason: "eligible_listings", assessment_ref: customer, profile_version: "p" });
  const none = { items: [], count: 0 };
  const impact = { customer_id: customer, previous: basis(3), current: basis(4), is_latest: true, stale: false, portfolios: [],
    status: "known", reason: null, association_snapshot: { source_version: 1, observed_at: "2026-12-12T02:20:00Z",
      valid_until: new Date(Date.now() + 3_600_000).toISOString(), complete: true },
    affected_contracts: none, unaffected_contracts: none, ended_contracts: none, upgrade_requests: none,
    other_contracts: { count: 1, items: [{ id: contract, version: 2, status: "effective", service_codes: ["RESEARCH_ACCESS"],
      follow_up: "own_terms_review" }] } };
  const ui = await mount(t, ({ url, method }) => method === "POST" ? receipt({ ...record, version: 12 })
    : Response.json(url.includes("/contract-impact") ? impact : { ...view, history: [run(4, "needs_review"), run(3, "eligible")] }));
  button(ui.panel(), "查詢受影響契約").click();
  await until(() => ui.panel().querySelector('form[aria-label="既有服務處理建議"]'));
  assert.match(ui.panel().textContent, /未使用模型的契約 1 件，依原契約條件另行判斷/);
  assert.match(ui.panel().textContent, /契約作業員的「我的工作」會列出此建議與理由.*建議本身不會變更契約/);
  const form = ui.panel().querySelector('form[aria-label="既有服務處理建議"]');
  const [target, handling] = form.querySelectorAll("select");
  ui.fill(target, contract);
  ui.fill(handling, "restrict_new_advice");
  ui.fill(form.querySelector("textarea"), "合成處理理由");
  await until(() => !button(form, "提出處理建議").disabled);
  button(form, "提出處理建議").click();
  await until(() => ui.panel().textContent.includes("已保存：既有服務處理建議"));
  assert.deepEqual(JSON.parse(ui.posts()[0].body),
    { action: "propose_service_handling", reason: "合成處理理由", contract_id: contract, handling: "restrict_new_advice" });
});

test("sales reads the available services without a reason, and has no command", async t => {
  const services = { customer_id: customer, evaluated_at: view.evaluated_at, state: "available", declined: false,
    selected_portfolio_refs: ["synthetic-c"], services: [{ portfolio_ref: "synthetic-c", listing_version: 1, name: "合成模型丙",
      description: "合成說明", offer: { service_name: "合成方案", term_months: 12, amount: "100.00", currency: "TWD" } }] };
  let current = services;
  const ui = await mount(t, ({ url }) => url.endsWith("/available-services") ? Response.json(current)
    : new Response(null, { status: 403 }), { as: "sales", hash: `/customers/${customer}` });
  const section = () => ui.document.querySelector('[aria-labelledby="available-services-title"]');
  await until(section);
  button(section(), "查詢可申辦服務").click();
  await until(() => section().textContent.includes("合成模型丙"));
  assert.match(section().textContent, /有可申辦的既有組合.*業務不能解除限制.*已選擇/);
  assert.deepEqual([...section().querySelectorAll("button, input, select, textarea")].map(node => node.textContent), ["重新查詢"]);
  current = { ...services, state: "none", services: [], selected_portfolio_refs: [] };
  button(section(), "重新查詢").click();
  await until(() => section().textContent.includes("目前無可提供的合適組合"));
  assert.doesNotMatch(section().textContent, /合成模型丙/);
  assert.equal(ui.posts().length, 0);
});

test("an unchanged confirmed No Match explains the disabled action on both surfaces and sends nothing", async t => {
  const confirmed = { ...record, progress: "no_match_confirmed", judgements: [{ ...saved, action: "confirm_no_match" }] };
  const ui = await mount(t, ({ url }) => Response.json(url.endsWith("/clarification") ? confirmed : noMatch));
  const check = root => {
    const action = button(root, "重新評估");
    assert.ok(action.disabled);
    const reason = root.querySelector("#" + action.getAttribute("aria-describedby"));
    assert.match(reason.textContent, /尚無新資料、新規則或核定重評事件/);
    action.click();
  };
  check(ui.panel());
  check(await ui.open());
  assert.equal(ui.posts().length, 0);
});

const originalRun = (evaluation_version, state) => ({
  evaluation_version, state, rule_version: view.rule_version, evaluated_at: view.evaluated_at,
});

test("an ongoing outage cannot be retried as a withdrawn No Match from an earlier evaluation", async t => {
  let current = { ...view, reason: "source_unavailable", candidates: [],
    history: [originalRun(4, "needs_review"), originalRun(3, "no_match")] };
  const ui = await mount(t, ({ url, method }) => method === "POST" ? receipt({ ...noMatch, version: 12 })
    : Response.json(url.endsWith("/clarification") ? record : current));
  const check = root => {
    const action = button(root, "重新評估");
    assert.ok(action.disabled);
    assert.match(root.querySelector("#" + action.getAttribute("aria-describedby")).textContent, /來源恢復後.*重新整理/);
    action.click();
  };
  check(ui.panel());
  check(await ui.open());
  button(ui.dialog(), "關閉").click();
  await until(() => !ui.dialog());
  assert.equal(ui.posts().length, 0);
  current = { ...current, stale: true, reason: "evaluation_stale" };
  button(ui.panel(), "重新整理").click();
  await until(() => ui.panel().textContent.includes("結果已過期"));
  button(ui.panel(), "重新評估").click();
  await until(() => ui.panel().textContent.includes("目前無可提供的合適組合"));
  assert.equal(ui.posts().length, 1);
  assert.deepEqual(JSON.parse(ui.posts()[0].body), { action: "evaluate" });
});

for (const [trigger, change] of [
  ["first evaluation", { evaluation_version: null, evaluated_at: null, reason: "evaluation_pending", candidates: [] }],
  ["new inputs", { stale: true, reason: "evaluation_stale" }],
  ["withdrawn evidence", { reason: "source_unavailable", stale: false, candidates: [], history: [originalRun(4, "no_match")] }],
]) {
  test(trigger + " enables a single evaluation until new facts arrive", async t => {
    const ui = await mount(t, ({ url, method }) => method === "POST" ? receipt({ ...noMatch, version: 12 })
      : Response.json(url.endsWith("/clarification") ? record : { ...view, ...change }));
    const action = button(ui.panel(), "重新評估");
    assert.equal(action.disabled, false);
    action.click();
    await until(() => ui.panel().textContent.includes("目前無可提供的合適組合"));
    const again = button(ui.panel(), "重新評估");
    assert.ok(again.disabled);
    again.click();
    assert.equal(ui.posts().length, 1);
    assert.deepEqual(JSON.parse(ui.posts()[0].body), { action: "evaluate" });
    assert.equal(ui.posts()[0].headers.get("If-Match"), '"11"');
  });
}
