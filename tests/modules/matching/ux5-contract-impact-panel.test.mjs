import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Bundle the production UI-08 route in memory. Only the HTTP boundary is synthetic.
const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

const customer = "00000000-0000-0000-0000-00000000000a";
const other = "00000000-0000-0000-0000-00000000000b";
const path = id => `/api/v1/customers/${id}/portfolio-matching`;
const impactPath = id => path(id) + "/contract-impact?previous_version=2&current_version=3";
const [contractA, contractB, contractC, contractD, upgradeId] = [1, 2, 3, 4, 5]
  .map(n => `00000000-0000-0000-0000-0000000000c${n}`);

const run = (evaluation_version, state) => ({ evaluation_version, state, rule_version: `rule-${evaluation_version}`,
  evaluated_at: `2026-12-1${evaluation_version}T02:20:00.000000Z` });
const history = [run(3, "needs_review"), run(2, "needs_review"), run(1, "no_match")];
const candidate = {
  portfolio_ref: "model-a", listing_version: 1, name: "合成模型甲", market: "TW", risk_level: "low",
  risk_as_of: "2026-12-13T02:00:00Z", description_version: "desc-1", description: "合成說明",
  state: "needs_review", reason: "fixed_offer_unavailable", offer: null,
};
const view = {
  ...history[0], version: 4, reason: "profile_incomplete", stale: false, clarification_requested: false,
  profile_version: "profile-3", assessment_ref: customer, cohort: null, declined: false, handoff_id: null,
  candidates: [candidate], history,
};

const supported = { conclusion: "supported", reason: "meets_versioned_rules" };
const outside = { conclusion: "not_supported", reason: "risk_outside_profile" };
const keeps = { portfolio_ref: "model-a", previous: supported, current: supported, affected: false, follow_up: null };
const loses = { portfolio_ref: "model-b", previous: supported, current: outside, affected: true,
  follow_up: "contract_adjustment_review" };
const group = (...items) => ({ items, count: items.length });
const contract = (id, status, ...portfolios) => ({ id, version: 7, status, portfolios });
const basis = version => ({ ...run(version, "eligible"), reason: "eligible_listings", assessment_ref: customer,
  profile_version: `profile-${version}` });

// Shape of apps/api/src/modules/matching/service.py::contract_impact.
function impact(patch = {}) {
  const side = (row, risk_level) => ({ ...row, listing_version: 1, risk_level });
  return {
    customer_id: customer, previous: basis(2), current: basis(3), is_latest: true, stale: false,
    portfolios: [
      { portfolio_ref: "model-a", previous: side(supported, "low"), current: side(supported, "low"), changed: false },
      { portfolio_ref: "model-b", previous: side(supported, "moderate"), current: side(outside, "high"), changed: true },
    ],
    status: "known", reason: null,
    association_snapshot: { source_version: 9, observed_at: "2026-12-13T02:30:00.000000Z",
      valid_until: new Date(Date.now() + 3_600_000).toISOString(), complete: true },
    affected_contracts: group(contract(contractB, "effective", keeps, loses)),
    unaffected_contracts: group(contract(contractA, "suspended", keeps)),
    other_contracts: group(),
    ended_contracts: group({ id: contractC, version: 2, status: "terminated", portfolio_refs: ["model-a"] }),
    upgrade_requests: group({ id: upgradeId, version: 1, preceding_contract_id: contractA,
      portfolios: [{ ...loses, follow_up: "upgrade_not_supported" }] }),
    ...patch,
  };
}
const unknown = reason => impact({ status: "unknown", reason, association_snapshot: null, affected_contracts: null,
  unaffected_contracts: null, other_contracts: null, ended_contracts: null, upgrade_requests: null });
const empty = () => impact({ affected_contracts: group(), unaffected_contracts: group(), ended_contracts: group(),
  upgrade_requests: group() });
const problem = (status, code) => Response.json({ code }, { status, headers: { "X-Correlation-Id": "request-" + status } });

const lists = /受影響契約 \d+ 件|不受影響服務 \d+ 件|升級申辦 \d+ 件|已結束契約 \d+ 件/;
const contractData = /0000000000c\d|來源版本與有效期限9/;

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, respondImpact, respondView = () => Response.json(view)) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=reviewer#/suitability/assessments/synthetic-id",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const actor = { key: "reviewer", roles: ["suitability_reviewer"], label: "合成人員", actor_type: "human",
    actor_id: "reviewer", group: "合成", authorization: "synthetic-reviewer" };
  const roster = [actor, { ...actor, key: "second", actor_id: "second", authorization: "synthetic-second" }];
  const requests = [];
  window.fetch = async (url, init) => {
    // The page's own read of answers and requirements is covered by ux5-clarification-case.test.mjs.
    if (url.includes("/clarification") && !init.method && !window.document.querySelector("dialog[open]")) return new Promise(() => {});
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: roster });
    const request = { url, method: init.method ?? "GET", headers: init.headers, signal: init.signal };
    requests.push(request);
    return url.includes("/contract-impact") ? respondImpact(request) : respondView(request);
  };
  window.eval(script);
  const panel = () => window.document.querySelector('[aria-labelledby="matching-title"]');
  await until(panel);
  const button = label => [...panel().querySelectorAll("button")].find(node =>
    typeof label === "string" ? node.textContent === label : label.test(node.textContent));
  const lookup = (id = customer) => {
    const field = panel().querySelector("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, id);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
    button("查詢").click();
  };
  const section = () => panel().querySelector('[aria-labelledby="contract-impact-title"]');
  const ask = async () => {
    await until(() => button("重新整理"));
    assert.ok(button("查詢受影響契約"), "S03.2 must offer the contract impact read");
    button("查詢受影響契約").click();
  };
  lookup();
  return { window, roster, panel, button, lookup, section, ask, requests, text: () => panel()?.textContent ?? "",
    impact: () => section()?.textContent ?? "",
    reads: () => requests.filter(r => r.url.includes("/contract-impact")).map(r => r.url) };
}

function table(ui, title) {
  const found = [...ui.section().querySelectorAll("table")].find(node => node.caption.textContent === title);
  assert.ok(found, `missing table ${title}`);
  return found.textContent;
}

test("affected contracts and unaffected services are separate, with versions and data times", async t => {
  const ui = await mount(t, () => Response.json(impact()));
  await until(() => ui.section());
  assert.match(ui.impact(), /尚未查詢評估 2 與評估 3/);
  assert.equal(ui.reads().length, 0);
  await ui.ask();
  await until(() => lists.test(ui.impact()));

  const affected = table(ui, "受影響契約 1 件");
  assert.ok(affected.includes(contractB) && !affected.includes(contractA));
  assert.match(affected, /版本 7 · 生效中合成模型甲（model-a）.*不受影響model-b支持 · .*不支持 · 超出有效風險範圍檢討契約調整/);
  const unaffected = table(ui, "不受影響服務 1 件");
  assert.ok(unaffected.includes(contractA) && !unaffected.includes(contractB));
  assert.match(unaffected, /暫停中/);
  assert.match(table(ui, "升級申辦 1 件"), new RegExp(`原契約 ${contractA}.*升級申辦不符合，原契約另行判斷`));
  assert.match(ui.impact(), new RegExp(`已結束契約 1 件，重評不會恢復其效力。${contractC} · 版本 2 · 已終止`));
  assert.match(table(ui, "模型條件變動 1 項"), /model-b支持.*上架版 1 · 風險 中不支持.*風險 高/);

  const facts = Object.fromEntries([...ui.section().querySelectorAll("dt")]
    .map(node => [node.textContent, node.nextElementSibling.textContent]));
  assert.match(facts["前次評估"], /^評估 2 · 2026\/12\/12.*10:20:00.*規則版本 rule-2 · Profile 版本 profile-2$/);
  assert.match(facts["本次評估"], /^評估 3 · 2026\/12\/13.*10:20:00.*規則版本 rule-3 · Profile 版本 profile-3$/);
  assert.match(facts["契約資料時點"], /2026\/12\/13.*10:30:00.*臺北時間/);
  assert.match(facts["契約來源版本與有效期限"], /^9 · 20/);

  // One GET per request. A handling is only proposed, and only for a contract still in force.
  assert.deepEqual([...ui.section().querySelectorAll("button")].map(node => node.textContent), ["提出處理建議", "重新查詢受影響契約"]);
  assert.ok(ui.section().querySelector('button[type="submit"]').disabled);
  const [contracts, handling] = ui.section().querySelectorAll("select");
  assert.deepEqual([...contracts.options].map(row => row.value), ["", contractB, contractA]);
  assert.deepEqual([...handling.options].map(row => row.textContent), ["請選擇", "續行原服務", "限縮新建議", "建議契約調整"]);
  assert.match(ui.impact(), /既有服務待決 · 受影響契約 1 件.*重評不會終止契約或下單賣出/);
  assert.deepEqual(ui.requests.map(r => [r.method, r.url]), [["GET", path(customer)], ["GET", impactPath(customer)]]);
});

test("only a complete source with no contracts reads as zero", async t => {
  const ui = await mount(t, () => Response.json(empty()));
  await ui.ask();
  await until(() => ui.impact().includes("受影響契約 0 件"));
  assert.match(ui.impact(), /不受影響服務 0 件/);
  assert.doesNotMatch(ui.impact(), /未知/);
});

for (const [reason, message] of [
  ["unavailable", "暫時無法取得契約資料"], ["incomplete", "契約資料不完整"],
  ["expired", "契約資料已過期"], ["unverified", "無法驗證契約資料"],
]) {
  test(`${reason} source is unknown, keeps the model comparison and can be read again`, async t => {
    const replies = [unknown(reason), impact()];
    const ui = await mount(t, () => Response.json(replies.shift()));
    await ui.ask();
    await until(() => ui.impact().includes("契約影響未知"));
    assert.ok(ui.impact().includes(message));
    assert.match(ui.impact(), /不可視為沒有影響.*契約資料時點尚未取得.*模型條件變動 1 項/);
    assert.doesNotMatch(ui.impact(), lists);
    ui.button("重新查詢受影響契約").click();
    await until(() => lists.test(ui.impact()));
    assert.doesNotMatch(ui.impact(), /未知/);
    assert.deepEqual(ui.reads(), Array(2).fill(impactPath(customer)));
  });
}

const misplaced = contract(contractA, "effective", loses);
for (const [name, patch] of [
  ["null list under known", { affected_contracts: null }],
  ["count that disagrees with the rows", { affected_contracts: { items: [], count: 1 } }],
  ["incomplete snapshot under known", { association_snapshot: { ...impact().association_snapshot, complete: false } }],
  ["missing snapshot", { association_snapshot: null }],
  ["lists under unknown", { status: "unknown", reason: "unavailable" }],
  ["unrecognized status", { status: "partial" }],
  ["affected contract listed as unaffected", { unaffected_contracts: group(misplaced) }],
  ["unaffected contract listed as affected", { affected_contracts: group(contract(contractB, "effective", keeps)) }],
  ["ended contract listed as in force", { unaffected_contracts: group(contract(contractA, "terminated", keeps)) }],
  ["one contract in two lists", { unaffected_contracts: group(contract(contractA, "effective", keeps), contract(contractB, "effective", keeps)) }],
  ["contract without models", { unaffected_contracts: group(contract(contractA, "effective")) }],
  ["undetermined model marked unaffected", { unaffected_contracts: group(contract(contractA, "effective",
    { ...keeps, current: { conclusion: "undetermined", reason: "profile_incomplete" } })) }],
  ["upgrade of an unlisted contract", { upgrade_requests: group({ ...impact().upgrade_requests.items[0], preceding_contract_id: contractD }) }],
  ["another customer", { customer_id: other }],
  ["another evaluation", { current: basis(4) }],
  ["another earlier evaluation", { previous: basis(1) }],
  ["invalid evaluation time", { current: { ...basis(3), evaluated_at: "2026-02-30T00:00:00Z" } }],
]) {
  test(`200 with ${name} is unknown and retries only this read`, async t => {
    const replies = [impact(patch), impact()];
    const ui = await mount(t, () => Response.json(replies.shift(), { headers: { "X-Correlation-Id": "request-200" } }));
    await ui.ask();
    await until(() => ui.section().querySelector('[data-state="failed"]'));
    assert.match(ui.impact(), /契約影響未知.*request-200/);
    assert.doesNotMatch(ui.impact(), lists);
    assert.doesNotMatch(ui.impact(), contractData);
    ui.button("重新載入").click();
    await until(() => lists.test(ui.impact()));
    assert.deepEqual(ui.requests.map(r => r.url), [path(customer), impactPath(customer), impactPath(customer)]);
  });
}

for (const [name, fail] of [
  ["503", () => problem(503, "unavailable")],
  ["422", () => problem(422, "matching_invalid_version")],
  ["invalid JSON", () => new Response("{")],
  ["network failure", () => Promise.reject(new TypeError("private network detail"))],
]) {
  test(`${name} after a known result removes it, stays unknown and can be retried`, async t => {
    let reads = 0;
    const ui = await mount(t, () => ++reads === 2 ? fail() : Response.json(impact()));
    await ui.ask();
    await until(() => lists.test(ui.impact()));
    ui.button("重新查詢受影響契約").click();
    await until(() => ui.section().querySelector('[data-state="failed"]'));
    assert.match(ui.impact(), /契約影響未知/);
    assert.doesNotMatch(ui.impact(), lists);
    assert.doesNotMatch(ui.impact(), contractData);
    assert.doesNotMatch(ui.impact(), /private network detail/);
    assert.match(ui.text(), /profile-3/);
    ui.button("重新載入").click();
    await until(() => lists.test(ui.impact()));
    assert.equal(ui.reads().length, 3);
  });
}

test("a read that never answers times out as unknown and can be retried", async t => {
  let reads = 0;
  const ui = await mount(t, ({ signal }) => ++reads > 1 ? Response.json(impact())
    : new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason))));
  const timers = [];
  ui.window.AbortSignal.timeout = milliseconds => {
    const controller = new ui.window.AbortController();
    timers.push({ milliseconds, controller });
    return controller.signal;
  };
  await ui.ask();
  await until(() => ui.impact().includes("查詢受影響契約中"));
  await until(() => reads === 1);
  assert.equal(timers[0].milliseconds, 30_000);
  timers[0].controller.abort();
  await until(() => ui.section().querySelector('[data-state="failed"]'));
  assert.match(ui.impact(), /契約影響未知/);
  assert.doesNotMatch(ui.impact(), lists);
  ui.button("重新載入").click();
  await until(() => lists.test(ui.impact()));
});

for (const [status, code] of [[401, "unauthenticated"], [403, "matching_staff_required"],
  [403, "COMPANY_CAPABILITY_NOT_APPROVED"], [404, "matching_subject_not_found"], [404, "matching_evaluation_not_found"]]) {
  test(`${status} ${code} removes contracts and the evaluation`, async t => {
    let reads = 0;
    const ui = await mount(t, () => ++reads === 1 ? Response.json(impact()) : problem(status, code));
    await ui.ask();
    await until(() => lists.test(ui.impact()));
    ui.button("重新查詢受影響契約").click();
    await until(() => ui.text().includes("無權限或找不到評估"));
    assert.ok(ui.text().includes("request-" + status) && !ui.section());
    assert.doesNotMatch(ui.text(), contractData);
    assert.doesNotMatch(ui.text(), /profile-3|合成模型甲|重新查詢|重新載入/);
  });
}

test("a refusal by the contract source alone removes contracts and keeps the evaluation", async t => {
  let reads = 0;
  const ui = await mount(t, () => ++reads === 1 ? Response.json(impact()) : problem(403, "matching_contract_access_denied"));
  await ui.ask();
  await until(() => lists.test(ui.impact()));
  ui.button("重新查詢受影響契約").click();
  await until(() => ui.section().querySelector('[data-state="denied"]'));
  assert.match(ui.impact(), /無權限讀取客戶契約.*request-403/);
  assert.doesNotMatch(ui.impact(), lists);
  assert.doesNotMatch(ui.impact(), contractData);
  assert.equal(ui.section().querySelector("button"), null);
  assert.match(ui.text(), /profile-3/);
});

for (const [name, late] of [["200", () => Response.json(impact())], ["403", () => problem(403, "matching_staff_required")],
  ["503", () => problem(503, "unavailable")]]) {
  test(`late ${name} for the previous customer cannot reach the next one`, async t => {
    const pending = Promise.withResolvers();
    const ui = await mount(t, ({ url }) => url === impactPath(customer) ? pending.promise
      : Response.json(impact({ customer_id: other, affected_contracts: group(contract(contractD, "effective", loses)) })));
    await ui.ask();
    await until(() => ui.reads().length === 1);
    ui.lookup(other);
    await until(() => ui.impact().includes("尚未查詢"));
    assert.equal(ui.requests[1].signal.aborted, true);
    await ui.ask();
    await until(() => ui.impact().includes(contractD));
    pending.resolve(late());
    await delay(30);
    assert.ok(ui.impact().includes(contractD) && !ui.impact().includes(contractB));
    assert.deepEqual(ui.reads(), [impactPath(customer), impactPath(other)]);
  });
}

test("switching identity clears contracts and ignores the earlier identity's late response", async t => {
  const pending = Promise.withResolvers();
  let reads = 0;
  const ui = await mount(t, () => ++reads === 1 ? Response.json(impact()) : pending.promise);
  await ui.ask();
  await until(() => lists.test(ui.impact()));
  ui.button("重新查詢受影響契約").click();
  await until(() => reads === 2);
  assert.doesNotMatch(ui.text(), contractData);
  const select = ui.window.document.querySelector(".identity select");
  Object.getOwnPropertyDescriptor(ui.window.HTMLSelectElement.prototype, "value").set.call(select, "second");
  select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  await until(() => ui.requests[2].signal.aborted);
  await until(() => ui.panel() && !ui.section());
  ui.lookup();
  await until(() => ui.impact().includes("尚未查詢"));
  assert.equal(ui.requests.at(-1).headers.get("Authorization"), "synthetic-second");
  pending.resolve(Response.json(impact()));
  await delay(30);
  assert.match(ui.impact(), /尚未查詢/);
  assert.doesNotMatch(ui.text(), contractData);
});

test("an identity that lost the reviewer role during the read sees no contracts", async t => {
  const ui = await mount(t, () => Response.json(impact()));
  await until(() => ui.section());
  ui.roster[0] = { ...ui.roster[0], roles: ["sales"] };
  await ui.ask();
  await until(() => ui.text().includes("MATCHING_IDENTITY"));
  assert.doesNotMatch(ui.text(), contractData);
  assert.ok(!ui.section());
});

test("a historical evaluation never shows or requests today's contracts as its basis", async t => {
  const pending = Promise.withResolvers();
  let reads = 0;
  const ui = await mount(t, () => ++reads === 1 ? Response.json(impact()) : pending.promise, ({ url }) => Response.json(
    url.endsWith("?evaluation_version=2") ? { ...view, ...history[1], profile_version: "profile-2" } : view));
  await ui.ask();
  await until(() => lists.test(ui.impact()));
  ui.button("重新查詢受影響契約").click();
  await until(() => reads === 2);
  ui.button(/^第 2 次/).click();
  await until(() => ui.text().includes("歷史評估 · 唯讀"));
  pending.resolve(Response.json(impact()));
  await delay(30);
  assert.match(ui.impact(), /只反映查詢當下，不是這次歷史評估的依據/);
  assert.doesNotMatch(ui.impact(), lists);
  assert.doesNotMatch(ui.text(), contractData);
  assert.equal(ui.section().querySelector("button"), null);
  assert.equal(ui.reads().length, 2);
  ui.button("回目前版本").click();
  await until(() => ui.impact().includes("尚未查詢"));
  assert.equal(ui.reads().length, 2);
});

test("a superseded comparison shows no contracts, and a stale one says it needs a new evaluation", async t => {
  const replies = [impact({ is_latest: false }), impact({ stale: true })];
  const ui = await mount(t, () => Response.json(replies.shift()));
  await ui.ask();
  await until(() => ui.impact().includes("已不是最新評估"));
  assert.match(ui.impact(), /契約影響未知/);
  assert.doesNotMatch(ui.impact(), lists);
  assert.doesNotMatch(ui.impact(), contractData);
  ui.button("重新查詢受影響契約").click();
  await until(() => lists.test(ui.impact()));
  assert.match(ui.impact(), /來源資料在評估 3 之後已有變動，以下結果需重新評估後再確認/);
});

test("contracts become unknown when their validity window ends on screen", async t => {
  const soon = impact();
  const ui = await mount(t, () => {
    soon.association_snapshot.valid_until = new Date(Date.now() + 400).toISOString();
    return Response.json(soon);
  });
  await ui.ask();
  await until(() => lists.test(ui.impact()));
  await until(() => ui.impact().includes("契約資料已過期"));
  assert.doesNotMatch(ui.impact(), lists);
  assert.doesNotMatch(ui.impact(), contractData);
  assert.ok(ui.button("重新查詢受影響契約"));
});

test("without an earlier evaluation the impact is unknown and nothing is requested", async t => {
  const ui = await mount(t, () => assert.fail("must not be requested"), () => Response.json({ ...view, history: [history[0]] }));
  await until(() => ui.section());
  assert.match(ui.impact(), /沒有較早的評估可比較，契約影響未知/);
  assert.equal(ui.section().querySelector("button"), null);
  assert.equal(ui.reads().length, 0);
});

test("missing data and own terms are awaiting decisions, not reported as unsuitable", async t => {
  const row = (reason, follow_up) => ({ ...loses, current: { conclusion: "undetermined", reason }, follow_up });
  const ui = await mount(t, () => Response.json(impact({ affected_contracts: group(
    contract(contractB, "effective", row("portfolio_not_evaluated", "awaiting_data")),
    contract(contractD, "accepted", row("listing_unavailable", "own_terms_review"))) })));
  await ui.ask();
  await until(() => lists.test(ui.impact()));
  const affected = table(ui, "受影響契約 2 件");
  assert.match(affected, /無法判斷 · 該次評估未涵蓋此模型待補資料/);
  assert.match(affected, /公司已承接.*無法判斷 · 型錄未開放新訂閱依原契約條件另行判斷/);
  assert.doesNotMatch(affected, /不支持/);
});
