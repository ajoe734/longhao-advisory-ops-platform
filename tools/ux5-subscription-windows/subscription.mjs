// S04.1 to S04.3 screen states at 1440x900 from the built App. All answers are synthetic.
// collect records observations in hosted Chrome. evaluate judges them again without a browser.
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join, resolve, win32 } from "node:path";
import { fileURLToPath } from "node:url";

const origin = "https://synthetic.invalid";
const uid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:20:00Z", end = "2099-01-20T01:02:00Z", renewed = "2099-02-20T01:02:00Z";
const ended = "2026-12-21T06:00:00Z";
const [appId, contractId, otherId, customerId, paymentId, refundId] = [uid(1), uid(12), uid(40), uid(5), uid(20), uid(50)];
const paths = {
  progress: "/api/v1/subscriptions/applications/" + appId,
  review: `/api/v1/applications/${appId}/company-acceptance`,
  signature: `/api/v1/applications/${appId}/customer-signature`,
  contract: "/api/v1/contracts/" + contractId,
  rights: `/api/v1/customers/${customerId}/entitlements`,
};

// ---------------------------------------------------------------- synthetic answers
// The same shapes as apps/admin/tests/subscription-layout.test.mjs. test_receipt.py checks
// every answer against the product's openapi.yaml, so no field can be invented here.
const progress = {
  application_id: appId, application_version: 7, as_of: at, state: "review_in_progress", plan_id: "model_signal", plan_title: "模型訊號訂閱（合成）", policy_status: "TBD",
  relation: "parallel", billing_interval: "month", service_period: null, waiting_on: "company_acceptance", company_decision: null,
  other_contracts: [{ contract_id: otherId, state: "effective", service_codes: ["RESEARCH_ACCESS"], ends_at: end }],
  package_version_id: uid(6), package_sha256: null, fixed_total: { amount: "1200.00", currency: "TWD" }, shared_model_ref: null,
  portfolios: [{ portfolio_ref: "PORT-SYN-01", listing_version: 1, description_version: "desc-1", offer_version: "offer-1" }],
  preceding_contract_id: null, handoff_id: null, evaluation_version: 3, customer_signature: { state: "verified", at, id: uid(7) },
  checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" }, company_acceptance: "pending", contract_id: null, contract_state: null,
  effective_at: null, termination_effective_at: null, payment: { state: "received", id: paymentId }, refund: null,
  entitlement: { state: "locked", active_ids: [] }, legendflow: { state: "pending", receipt: null }, can_revise: false, can_withdraw: false,
};
const accepted = { ...progress, state: "accepted", company_acceptance: "accepted", contract_id: contractId, contract_state: "accepted" };
const active = {
  ...accepted, contract_state: "effective", effective_at: at, waiting_on: "website", service_period: { starts_at: at, ends_at: end },
  payment: { state: "confirmed", id: paymentId }, entitlement: { state: "active", active_ids: [uid(31)] },
  legendflow: { state: "unknown", receipt: null, event_ref: "legendflow-activation:" + appId, submitted_at: at, last_checked_at: at, next_check_at: at,
    escalation_required_at: at, backfilled_at: null, retried_at: null },
};
const review = {
  id: appId, tenant_id: uid(4), version: 7, customer_id: customerId, package_version_id: uid(6), state: "review_in_progress", customer_signature_id: uid(7),
  kyc_status: "approved", kyc_submission_id: uid(8), suitability_status: "suitable", suitability_assessment_id: uid(9), business_clearance: "approved",
  business_clearance_id: uid(10), payment_status: "paid", payment_id: paymentId, company_accepted_at: null, contract_id: null, decisions: [],
  customer_data_return: null,
};
// Another acceptor returned the terms, then the customer changed and signed them again.
const revised = {
  ...review, version: 10, customer_signature_id: uid(71), suitability_assessment_id: uid(72),
  decisions: [{ id: uid(70), tenant_id: uid(4), version: 1, created_at: at, updated_at: at, allowed_actions: [], application_id: appId,
    decision: "request_changes", actor_id: uid(92), decided_at: at, decision_evidence_ids: [uid(7)], intended_effective_at: null, contract_id: null,
    correction_items: ["contract_terms"] }],
};
const service = {
  contract_service_id: uid(13), service_code: "MODEL_SIGNAL", service_period_start: at, service_period_end: end, auto_renew: false,
  can_authorize_renewal: false, renewal_instruction: null, untaxed_service_amount: { amount: "1200.00", currency: "TWD" }, status: "active",
};
const contract = {
  id: contractId, tenant_id: uid(4), version: 2, created_at: at, updated_at: at, customer_id: customerId, application_id: appId,
  allowed_actions: ["create_contract_amendment", "terminate_contract"], package_version_id: uid(6), state: "effective", customer_signed_at: at,
  company_accepted_at: at, effective_at: at, service_starts_at: at, service_ends_at: end, terminated_at: null, termination_requested_at: null,
  termination_effective_at: null, preceding_contract_id: null,
  service_selections: [{ service_code: "MODEL_SIGNAL", offer_version: "offer-1", quantity: 1, billing_interval: "month",
    quoted_price: { currency: "TWD", amount: "1200.00" }, tax_mapping_version: "tax-2026" }],
  services: [service],
};
const right = (n, contract_id, service_code, more = {}) => ({
  id: uid(n), contract_id, service_code, state: "active", version: 1, tenant_id: uid(4), customer_id: customerId, created_at: at, updated_at: at,
  allowed_actions: [], valid_from: at, valid_until: end, last_decision_id: uid(14), restriction_codes: [], ...more,
});
const own = right(31, contractId, "MODEL_SIGNAL"), other = right(32, otherId, "RESEARCH_ACCESS");
const rights = items => ({ items, next_cursor: null, as_of: at });
const signature = {
  application_id: appId, state: "unknown", provider_state: null, checked_at: "2026-12-12T03:20:00Z",
  session: { id: uid(73), tenant_id: uid(4), version: 1, created_at: at, updated_at: at, allowed_actions: [], purpose: "customer_application",
    subject_id: appId, provider_session_ref: "synthetic-session-1", redirect_url: "https://signing.example.invalid/original", expires_at: end, status: "pending" },
};
const outage = { type: "about:blank", title: "Service Unavailable", status: 503, code: "subscription_source_unavailable",
  detail: "訂閱進度暫時無法查詢", correlation_id: uid(81), retryable: true };
const identities = [["company-acceptor", "公司承接人（合成）", "company_acceptor"], ["contract-operator", "契約營運（合成）", "contract_operator"]]
  .map(([key, label, role], i) => ({ key, label, actor_id: uid(90 + i), actor_type: "human", roles: [role], group: "合成", authorization: "synthetic-" + key }));
const base = { progress, review, contract, rights: rights([own, other]), signature };
// The answers that are not the base ones, by state.
const worlds = {
  auto: { progress: { ...accepted, waiting_on: "service_start", service_period: { starts_at: end, ends_at: renewed },
    payment: { state: "confirmed", id: paymentId }, entitlement: { state: "eligible", active_ids: [] } } },
  payment: { progress: { ...accepted, waiting_on: "payment", payment: { state: "pending", id: paymentId } } },
  signature: { progress: { ...progress, state: "draft", waiting_on: "signature_result", customer_signature: { state: "unknown", at: null, id: null },
    payment: { state: "pending", id: null } } },
  website: { progress: active },
  consent: { progress: active },
  refund: {
    progress: { ...active, contract_state: "terminated", termination_effective_at: ended, waiting_on: "refund",
      service_period: { starts_at: at, ends_at: ended }, refund: { state: "reconciliation_required", id: refundId, confirmed_at: null },
      entitlement: { state: "revoked", active_ids: [] }, legendflow: { ...active.legendflow, state: "stopped", next_check_at: null, escalation_required_at: null } },
    contract: { ...contract, version: 3, state: "terminated", allowed_actions: [], terminated_at: ended, termination_requested_at: at,
      termination_effective_at: ended, services: [{ ...service, status: "revoked" }] },
    rights: rights([{ ...own, state: "revoked" }, other]),
  },
  upcoming: {
    progress: active,
    contract: { ...contract, version: 3, service_ends_at: renewed, services: [service, { ...service, contract_service_id: uid(15),
      service_period_start: end, service_period_end: renewed, status: "eligible" }] },
    rights: rights([own, right(33, contractId, "MODEL_SIGNAL", { state: "eligible", valid_from: end, valid_until: renewed }), other]),
  },
  parallel: { progress: active },
};
/** Every synthetic answer used here, with the openapi schema it has to satisfy. */
export function answers() {
  const schemas = { progress: "SubscriptionProgress", contract: "Contract" };
  const rows = [["CompanyAcceptanceReview", revised], ["Problem", outage], ["CustomerSignatureStatus", signature]];
  for (const world of [base, ...Object.values(worlds)]) {
    for (const [name, value] of Object.entries(world)) {
      if (schemas[name]) rows.push([schemas[name], value]);
      if (name === "review") rows.push(["CompanyAcceptanceReview", value]);
      if (name === "rights") rows.push(...value.items.map(row => ["Entitlement", row]));
    }
  }
  return rows;
}

export function respond(world, method, path) {
  if (method !== "GET") return null; // No state here is allowed to submit a command.
  const versioned = body => ({ status: 200, body, headers: { ETag: `"${body.version}"` } });
  switch (path) {
    case "/health/ready": return { status: 200, body: { status: "ready", modules: ["M01", "M02"].map(module_id => ({ module_id, status: "loaded" })) } };
    case "/internal/platform/dev-identities": return { status: 200, body: { items: identities } };
    case paths.progress: return world.outage ? { status: 503, body: outage } : { status: 200, body: world.progress };
    case paths.review: return versioned(world.review);
    case paths.signature: return { status: 200, body: world.signature };
    case paths.contract: return versioned(world.contract);
    case paths.rights: return { status: 200, body: world.rights };
    default: return { status: 200, body: { items: [] }, unhandled: true };
  }
}

// ---------------------------------------------------------------- what each state has to show
const panel = 'section[aria-labelledby="subscription-progress"]', matrix = "table.case-matrix", summary = 'dl[aria-label="案件摘要"]';
const drawer = "dialog[open]", failed = 'section[aria-label="訂閱進度載入失敗"]';
const decide = "處理公司承接決定", change = "契約變更、續期與終止";
// texts have to be exposed inside the viewport of this image. controls are "kind:label" in the
// scope: true enabled, false disabled, "absent" none. offered has to match a control, forbid must not.
const shot = (name, scope, texts, more = {}) => ({ name, scope, texts, controls: {}, values: {}, checked: [], absent: [], ...more });
const spec = (screen, state, as, route, shots, more = {}) => ({ screen, state, as, route, shots, reads: [], ...more });
const [caseRoute, contractRoute] = ["/applications/" + appId, "/contracts/" + contractId];
const manual = "手動|標記|通過|收款|核准";
const draft = { values: { "text:理由代碼": "TERMS_REVIEW" }, checked: ["radio:退回補正", "checkbox:方案或契約條款"] };

export const plan = {
  auto: spec("S04.1", "正常自動推進", "contract-operator", caseRoute, [
    shot("matrix", matrix, ["前置條件已完成，等待服務起始", "到期自動重驗後啟用，不需手動開通", "原款項 " + paymentId], { blocking: [], buttons: 0 }),
    shot("summary", summary, ["等待服務起始", "到期自動重驗並啟用"]),
    shot("panel", panel, ["申辦狀態"], { controls: { "button:重新查詢": true }, forbid: manual }),
  ]),
  payment: spec("S04.1", "款項待查", "contract-operator", caseRoute, [
    shot("matrix", matrix, ["由財會查核原交易，請勿再次付款。", "款項待查", "原款項 " + paymentId], {
      blocking: ["財會收款"], buttons: 0, absent: ["洗錢", "制裁", "命中", "可疑"] }),
    shot("summary", summary, ["款項待查", "財會", "查核原交易"]),
    shot("panel", panel, ["申辦狀態"], { controls: { "button:重新查詢": true }, forbid: manual }),
  ]),
  signature: spec("S04.1", "簽署結果未知", "contract-operator", caseRoute, [
    shot("matrix", matrix, ["簽署結果待查", "先查原簽署，查明前不可重新簽署"], { blocking: ["客簽", "公司承接"], buttons: 0 }),
    shot("lookup", panel, ["原簽署事件 synthetic-session-1", "最後查詢", "結果查明前不可要求客戶重新簽署"], {
      controls: { "button:查詢原簽署": true }, forbid: "建立契約客簽|重新簽署|重簽" }),
  ], { reads: [paths.signature] }),
  website: spec("S04.1", "前台未開通", "contract-operator", caseRoute, [
    shot("matrix", matrix, ["待查原回執", "已開通", "查原開通事件"], { blocking: ["LegendFlow 同步"], buttons: 0 }),
    shot("notice", panel, ["內部權益有效，網站可用性待確認。不需再次付款或簽署。", "負責 資訊維運"], {
      controls: { "button:恢復原開通事件": true }, forbid: "付款|收款|簽署|重簽" }),
  ]),
  outage: spec("S04.1", "資料載入錯誤", "contract-operator", caseRoute, [
    shot("unavailable", failed, ["目前無法確認訂閱進度", "舊資料・最後成功載入", "申辦版本 7"], {
      controls: { "button:重新查詢": true }, absent: ["等待客戶簽署", "尚未簽署", "未付款", "款項待查", "等待財會確認"] }),
    shot("restored", panel, ["待公司決定"], { controls: { "button:重新查詢": true } }),
  ]),
  undecided: spec("S04.2", "待決定", "company-acceptor", caseRoute, [
    shot("reason", drawer, ["必要審查已具備，待確認服務容量與承接決定", "待決原因", "只適用本申辦，不影響同客戶其他契約"]),
    shot("choices", drawer, ["請先選擇決定", "理由代碼（內部，不對客）"], {
      controls: { "radio:確認承接": true, "radio:退回補正": true, "radio:不承接": true, "button:請先選擇決定": false } }),
  ], { reads: [paths.review] }),
  changed: spec("S04.2", "客戶更新條件", "company-acceptor", caseRoute, [
    shot("conflict", drawer, ["申辦內容已改變（原版本 7），請重看新版再確認。草稿已保留。"], {
      controls: { "button:重載版本": true, "button:退回補正": false }, ...draft }),
    shot("kept", drawer, ["補正項目（至少一項）", "方案或契約條款"], { controls: { "button:退回補正": false }, ...draft }),
    shot("reloaded", drawer, ["版本 10・審核中", uid(71)], { controls: { "button:退回補正": true, "button:重載版本": "absent" }, ...draft }),
  ], { reads: [paths.review] }),
  capacity: spec("S04.2", "暫無合格容量", "company-acceptor", caseRoute, [
    shot("none", drawer, ["無法承接。請退回補正重新約定起始，或作成不承接；不可先開通再補足人員。", "沒有可行的承接安排"], {
      controls: { "button:確認承接": false, "radio:退回補正": true, "radio:不承接": true }, checked: ["radio:沒有可行的承接安排"] }),
    shot("later", drawer, ["客戶同意新起始的證據 ID", "目前無合格容量，客戶已同意較晚起始"], {
      controls: { "button:確認承接": false }, values: { "text:客戶同意新起始的證據 ID": "" } }),
    shot("consented", drawer, ["服務自 2099年2月1日", "客戶同意新起始的證據 ID"], {
      controls: { "button:確認承接": true }, values: { "text:客戶同意新起始的證據 ID": uid(62) } }),
  ], { reads: [paths.review] }),
  denied: spec("S04.2", "無權限", "contract-operator", caseRoute, [
    shot("denied", drawer, ["待授權承接人處理", "財會收款確認不能替代承接"], {
      controls: { "button:確認承接": "absent", "button:退回補正": "absent", "button:不承接": "absent", "radio:確認承接": "absent" },
      offered: "轉派|轉授權角色接手" }),
  ]),
  consent: spec("S04.3", "等待客戶同意", "contract-operator", contractRoute, [
    shot("waiting", drawer, ["等待客戶同意：新價尚未生效，原有效服務繼續。", "取消新價，維持原條件"], {
      controls: { "button:取消新價，維持原條件": true, "button:確認變更": false }, values: { "text:固定費用": "1500.00", "text:客戶同意證據 ID": "" } }),
    shot("service", drawer, ["MODEL_SIGNAL・使用中", "本契約受影響的權益"]),
    shot("cancelled", drawer, ["目前期間至", "確認變更"], {
      controls: { "button:確認變更": true, "button:取消新價，維持原條件": "absent" }, values: { "text:固定費用": "1200.00" } }),
  ], { reads: [paths.contract, paths.rights] }),
  refund: spec("S04.3", "終止已生效，退款待查", "contract-operator", contractRoute, [
    shot("timeline", drawer, ["退款待查，不影響終止日期", "終止已生效", "原退款 " + refundId, "MODEL_SIGNAL・已失效"], {
      controls: { "button:重新查詢退款": true, "button:確認變更": false }, forbid: "恢復|重新啟用" }),
  ], { reads: [paths.contract, paths.rights, paths.progress] }),
  upcoming: spec("S04.3", "續約尚未開始", "contract-operator", contractRoute, [
    shot("renewal", drawer, ["續約尚未開始：MODEL_SIGNAL 於 2099年1月20日", "原期間照原日期結束", "MODEL_SIGNAL・使用中", "MODEL_SIGNAL・等待起始"]),
  ], { reads: [paths.contract, paths.rights] }),
  parallel: spec("S04.3", "原契約仍並行", "contract-operator", contractRoute, [
    shot("remaining", drawer, ["RESEARCH_ACCESS・契約 " + otherId + "・使用中", "變更後仍保留的其他契約權益", "只影響這一份契約"], {
      checked: ["radio:單約終止"], absent: ["此客戶沒有其他有效契約權益"] }),
  ], { reads: [paths.contract, paths.rights] }),
};

// ---------------------------------------------------------------- judging recorded observations
const named = (controls, key) => {
  const [, kind, label] = key.match(/^(\w+):(.*)$/);
  return controls.filter(row => row.kind === kind && (["button", "link"].includes(kind) ? row.name === label : row.name.startsWith(label)));
};

/** Named checks of one image. Every one has to hold. */
export function judge(want, seen, as, route) {
  const checks = {};
  const say = (name, ok) => { checks[name] = Boolean(ok); };
  say("1440×900 zh-TW 臺北時區", seen.viewport?.join() === "1440,900,1" && seen.language === "zh-TW" && seen.lang === "zh-Hant" && seen.zone === "Asia/Taipei");
  say("操作身分 " + as, seen.role === as);
  say("畫面位置 " + route, seen.route === route);
  say("頁面沒有水平捲動", seen.width?.[0] > 0 && seen.width[0] <= seen.width[1]);
  for (const text of want.texts) say("看得到「" + text + "」", seen.texts?.some(row => row.text === text && row.exposed === true));
  for (const text of want.absent) say("沒有「" + text + "」", typeof seen.page === "string" && seen.page && !seen.page.includes(text));
  const controls = seen.controls ?? [];
  for (const [key, state] of Object.entries(want.controls)) {
    const rows = named(controls, key);
    if (state === "absent") say("沒有 " + key, seen.controls && !rows.length);
    else say((state ? "可用 " : "停用 ") + key, rows.length === 1 && rows[0].enabled === state);
  }
  for (const [key, value] of Object.entries(want.values)) {
    const rows = named(controls, key);
    say(key + " 為「" + value + "」", rows.length === 1 && rows[0].value === value);
  }
  for (const key of want.checked) {
    const rows = named(controls, key);
    say("已選 " + key, rows.length === 1 && rows[0].checked === true);
  }
  if (want.forbid) say("沒有操作符合 " + want.forbid, seen.controls && !controls.some(row => new RegExp(want.forbid).test(row.name)));
  if (want.offered) say("有操作符合 " + want.offered, controls.some(row => row.enabled && new RegExp(want.offered).test(row.name)));
  if (want.blocking) say("阻塞項為 " + (want.blocking.join("、") || "無"), JSON.stringify(seen.blocking) === JSON.stringify(want.blocking));
  if (want.buttons === 0) say("此區沒有按鈕", seen.controls && !controls.some(row => row.kind !== "link"));
  return checks;
}

/** One row for each planned state. A state without its own observation is not run, never passed. */
export function evaluate(traces) {
  return Object.entries(plan).map(([id, want]) => {
    const row = { id, screen: want.screen, state: want.state, status: "not_run", reason: "沒有此狀態的觀察", checks: {}, shots: [], steps: [] };
    const trace = traces[id];
    if (!trace) return row;
    row.steps = trace.steps;
    row.shots = trace.shots.map(({ name, file, sha256 }) => ({ name, file, sha256 }));
    if (trace.id !== id || trace.toolErrors.length) {
      return { ...row, status: "tool_error", reason: trace.toolErrors.join(" / ") || "觀察與狀態不符" };
    }
    const names = want.shots.map(item => item.name);
    row.checks["截圖步驟 " + names.join("、")] = JSON.stringify(trace.shots.map(item => item.name)) === JSON.stringify(names);
    for (const item of want.shots) {
      const seen = trace.shots.find(found => found.name === item.name);
      if (!seen) continue;
      for (const [name, ok] of Object.entries(judge(item, seen, want.as, want.route))) row.checks[item.name + "：" + name] = ok;
    }
    row.checks["沒有送出命令"] = trace.calls.every(call => call.method === "GET");
    row.checks["沒有頁面錯誤"] = !trace.errors.length;
    for (const path of want.reads) row.checks["讀取 " + path] = trace.calls.some(call => call.method === "GET" && call.path === path && call.status === 200);
    const missing = Object.keys(row.checks).filter(name => !row.checks[name]);
    row.status = trace.mismatch || missing.length ? "failed" : "passed";
    row.reason = [trace.mismatch && "停在：" + trace.mismatch, ...missing, ...trace.errors].filter(Boolean).join("；");
    return row;
  });
}

// ---------------------------------------------------------------- hosted browser
const hash = data => createHash("sha256").update(data).digest("hex");

// Runs in the page. The first text is centred, then every text has to be on screen and not covered.
const observe = ({ scope, texts }) => {
  const clean = value => (value ?? "").replace(/\s+/g, " ").trim();
  const root = document.querySelector(scope);
  const holds = (el, text) => clean(el.innerText).includes(text);
  const leaves = text => [root, ...root.querySelectorAll("*")].filter(el => holds(el, text) && ![...el.children].some(child => holds(child, text)));
  leaves(texts[0])[0]?.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
  const exposed = el => {
    const box = el.getBoundingClientRect(), line = el.getClientRects()[0];
    if (!line?.width || !line.height || box.top < 0 || box.left < 0 || box.bottom > innerHeight || box.right > innerWidth) return false;
    return el.contains(document.elementFromPoint(line.x + line.width / 2, line.y + line.height / 2));
  };
  const kind = el => el.tagName === "BUTTON" ? "button" : el.tagName === "A" ? "link" : ["radio", "checkbox"].includes(el.type) ? el.type : "text";
  return {
    texts: texts.map(text => ({ text, exposed: leaves(text).some(exposed) })),
    text: clean(root.innerText), page: clean(document.body.innerText),
    controls: [...root.querySelectorAll("button, a[href], input, select, textarea")].filter(el => el.getClientRects().length).map(el => ({
      kind: kind(el), name: clean((["button", "link"].includes(kind(el)) ? el : el.closest("label"))?.innerText),
      enabled: !el.matches(":disabled") && !el.readOnly, checked: el.checked ?? null, value: ["button", "link"].includes(kind(el)) ? null : el.value,
    })),
    blocking: [...document.querySelectorAll('.case-matrix tr[data-blocking="true"] th')].map(el => clean(el.innerText)),
    route: location.hash.slice(1), role: document.querySelector(".identity select")?.value ?? null, language: navigator.language,
    lang: document.documentElement.lang, zone: Intl.DateTimeFormat().resolvedOptions().timeZone, viewport: [innerWidth, innerHeight, devicePixelRatio],
    width: [document.documentElement.scrollWidth, document.documentElement.clientWidth],
  };
};

// Each step is recorded, so a failure carries its own way to reproduce it.
async function execute(id, page, world, act, take) {
  const dialog = page.locator(drawer);
  const button = (name, root = page) => root.getByRole("button", { name, exact: true });
  const press = (name, root) => act("按「" + name + "」", () => button(name, root).click());
  const pick = name => act("選「" + name + "」", () => dialog.getByLabel(name).check());
  const fill = (name, value) => act("填「" + name + "」" + value, () => dialog.getByLabel(name).fill(value));
  const see = (text, root = page) => act("等到「" + text + "」", () => root.getByText(text, { exact: false }).first().waitFor());
  if (plan[id].route === caseRoute) await act("等到條件矩陣", () => page.locator(matrix).waitFor());
  else await act("等到契約可操作", () => button(change).and(page.locator("button:enabled")).waitFor());
  switch (id) {
    case "auto": case "payment":
      await take("matrix"); await take("summary"); return take("panel");
    case "signature":
      await take("matrix");
      await press("查詢原簽署");
      await see("原簽署事件 synthetic-session-1");
      return take("lookup");
    case "website":
      await take("matrix"); return take("notice");
    case "outage":
      world.outage = true;
      await act("訂閱進度改回 503", () => {});
      await press("重新查詢");
      await see("目前無法確認訂閱進度");
      await take("unavailable");
      world.outage = false;
      await act("訂閱進度恢復 200", () => {});
      await press("重新查詢");
      await act("等到條件矩陣", () => page.locator(matrix).waitFor());
      return take("restored");
  }
  if (plan[id].screen === "S04.2") {
    await press(decide);
    await act("等到抽屜", () => dialog.waitFor());
    if (id === "denied") return take("denied");
    await see("請先選擇決定", dialog);
    if (id === "undecided") {
      await take("reason"); return take("choices");
    }
    if (id === "changed") {
      await pick("退回補正");
      await pick("方案或契約條款");
      await fill("理由代碼", "TERMS_REVIEW");
      world.review = revised;
      await act("承接資料改為版本 10", () => {});
      await press("退回補正", dialog);
      await see("申辦內容已改變", dialog);
      await take("conflict"); await take("kept");
      await press("重載版本", dialog);
      await see("版本 10・", dialog);
      return take("reloaded");
    }
    await pick("確認承接");
    await fill("理由代碼", "CAPACITY");
    await pick("沒有可行的承接安排");
    await take("none");
    await pick("目前無合格容量，客戶已同意較晚起始");
    await fill("約定服務起始", "2099-02-01T09:00");
    await take("later");
    await fill("客戶同意新起始的證據 ID", uid(62));
    return take("consented");
  }
  await press(change);
  await act("等到抽屜", () => dialog.waitFor());
  await see("RESEARCH_ACCESS・契約", dialog);
  if (id === "refund") {
    await see("原退款 " + refundId, dialog);
    return take("timeline");
  }
  if (id === "upcoming") return take("renewal");
  if (id === "parallel") {
    await pick("單約終止");
    return take("remaining");
  }
  await press("接續目前期間", dialog);
  await fill("固定費用", "1500.00");
  await take("waiting"); await take("service");
  await press("取消新價，維持原條件", dialog);
  return take("cancelled");
}

async function observeState(id, browser, dist, out, layout) {
  const want = plan[id];
  const world = { ...base, ...worlds[id] };
  const trace = { id, meta: null, steps: [], calls: [], shots: [], errors: [], toolErrors: [], mismatch: "" };
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
  const page = await context.newPage();
  page.setDefaultTimeout(15_000);
  page.on("pageerror", error => trace.errors.push(String(error)));
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    try {
      if (url.origin !== origin) throw new Error("unexpected request " + url.origin);
      if (url.pathname.startsWith("/admin/")) return await route.fulfill({ path: join(dist, url.pathname.slice(7) || "index.html") });
      const reply = respond(world, request.method(), url.pathname);
      trace.calls.push({ method: request.method(), path: url.pathname + url.search, request: request.postData(), status: reply?.status ?? null,
        response: url.pathname.startsWith("/api/v1/") ? reply?.body ?? null : null, unhandled: reply?.unhandled ?? false });
      if (!reply) return await route.abort("connectionreset");
      return await route.fulfill({ status: reply.status, json: reply.body, headers: reply.headers ?? {} });
    } catch (error) {
      trace.toolErrors.push(String(error));
      await route.abort().catch(() => {});
    }
  });
  let step = "開啟頁面";
  const act = async (name, run) => {
    step = name;
    trace.steps.push(name);
    await run();
  };
  const take = async name => {
    const target = want.shots.find(item => item.name === name);
    await act("截圖 " + name, () => page.locator(target.scope).waitFor());
    await page.evaluate(() => document.fonts.ready.then(() => true));
    const seen = await page.evaluate(observe, { scope: target.scope, texts: target.texts });
    const image = await page.screenshot(), sha256 = hash(image);
    // The product's own test already kept this very picture, or an earlier step did. Point at it.
    const kept = layout.find(item => item.sha256 === sha256) ?? trace.shots.find(item => item.sha256 === sha256);
    const file = kept?.file ?? `${id}-${name}.png`;
    if (!kept) writeFileSync(join(out, file), image);
    trace.shots.push({ name, file, sha256, ...seen });
  };
  try {
    await page.goto(`${origin}/admin/?as=${want.as}#${want.route}`);
    trace.steps.push(`以 ${want.as} 開啟 #${want.route}`);
    await execute(id, page, world, act, take);
  } catch (error) {
    // Only a wait for the product to show or enable something counts against the product.
    if (error?.name === "TimeoutError" && step !== "開啟頁面") {
      trace.mismatch = step;
      writeFileSync(join(out, id + "-failure.png"), await page.screenshot());
    } else trace.toolErrors.push(step + "：" + String(error));
  } finally {
    await context.close();
  }
  return trace;
}

async function collect(out, layoutDir) {
  if (process.platform !== "win32" || process.env.GITHUB_ACTIONS !== "true") throw new Error("hosted Windows only");
  const meta = JSON.parse(readFileSync(join(out, "run.json"), "utf8"));
  const save = (name, value) => writeFileSync(join(out, name + ".json"), JSON.stringify(value, null, 2) + "\n");
  const { chromium } = createRequire(resolve("apps/admin/package.json"))("playwright");
  // The page locale does not reach native date fields. They follow the language of the browser itself.
  const browser = await chromium.launch({ headless: true, channel: "chrome", args: ["--lang=zh-TW"] });
  const layout = (existsSync(layoutDir) ? readdirSync(layoutDir) : []).filter(name => name.endsWith("-1440.png"))
    .map(name => ({ file: basename(layoutDir) + "/" + name, sha256: hash(readFileSync(join(layoutDir, name))) }));
  try {
    const executable = await chromePath(browser);
    save("browser", { meta, os: process.platform, channel: "chrome", executable, version: browser.version() });
    for (const id of Object.keys(plan)) {
      const trace = await observeState(id, browser, resolve("apps/admin/dist"), out, layout);
      save(id, { ...trace, meta });
      console.log(id, plan[id].state, trace.mismatch || trace.toolErrors.join(" / ") || "observed");
    }
  } finally {
    await browser.close();
  }
}

// browserType.executablePath() names the bundled Chromium, so ask the running process.
async function chromePath(browser) {
  const session = await browser.newBrowserCDPSession();
  const { arguments: [command] } = await session.send("Browser.getBrowserCommandLine");
  await session.detach();
  return win32.basename(command).toLowerCase();
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [command, ...args] = process.argv.slice(2);
  if (command === "collect") await collect(...args.map(path => resolve(path)));
  else if (command === "evaluate") process.stdout.write(JSON.stringify(evaluate(JSON.parse(readFileSync(0, "utf8")))));
  else if (command === "answers") process.stdout.write(JSON.stringify(answers()));
  else if (command === "plan") process.stdout.write(JSON.stringify(plan));
  else throw new Error("collect, evaluate, answers or plan");
}
