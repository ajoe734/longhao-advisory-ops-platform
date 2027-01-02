// S04.1 to S04.3 screen states at both product sizes from the built App. All answers are synthetic.
// collect records observations in hosted Chrome. evaluate judges them again without a browser.
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join, resolve, win32 } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";

export const PRODUCT = "72ec973a42b4e3a4f9af4533e1ce490bb896a286";
export const sizes = [[1440, 900], [1280, 800]];
export const layoutImages = [
  "S04.1-list", "S04.1", "S04.2", "S04.2-unknown", "S04.2-denied", "S04.1-website-unknown",
  "S04.3-instruction-denied", "S04.3-instruction", "S04.3-rights-unavailable", "S04.3",
  "S04.3-termination", "S04.3-unknown", "S04.3-recovered",
];

function checkMeta(meta) {
  const target = { os: "win32", channel: "chrome", sizes, locale: "zh-TW", zone: "Asia/Taipei" };
  if (meta.product !== PRODUCT || typeof meta.tool !== "string" || !/^[a-f0-9]{40}$/.test(meta.tool) || meta.tool === PRODUCT
    || ![meta.run, meta.attempt].every(value => typeof value === "string" && /^[1-9][0-9]*$/.test(value))
    || !isDeepStrictEqual(meta.target, target)) throw new Error("product/tool/run/attempt/target mismatch");
}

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
// scope: true enabled, false disabled, "absent" none. forbid must not match a control.
const shot = (name, scope, texts, more = {}) => ({ name, scope, texts, controls: {}, values: {}, checked: [], absent: [], layout: [], ...more });
const spec = (screen, state, as, route, shots, more = {}) => ({ screen, state, as, route, shots, reads: [], ...more });
const [caseRoute, contractRoute] = ["/applications/" + appId, "/contracts/" + contractId];
const transfer = "轉授權角色接手";
const manual = "手動|標記|通過|收款|核准";
const draft = { values: { "text:理由代碼": "TERMS_REVIEW" }, checked: ["radio:退回補正", "checkbox:方案或契約條款"] };
const capacityPromises = ["公司可提供您申辦的服務", "服務自", "服務自約定條件完成後開始", "服務自 2099年2月1日"];
const capacityExclusiveForbid = ["公司可提供您申辦的服務", "服務自"];
const capacityBlocked = "目前無法確認承接，暫不顯示承接通知。";
const capacityConsented = "公司可提供您申辦的服務，服務自 2099年2月1日 上午9:00（臺北） 起。";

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
    shot("matrix", matrix, ["待查原回執", "已開通", "查原開通事件"], { blocking: ["LegendFlow 同步"], buttons: 0, layout: ["S04.1-website-unknown"] }),
    shot("notice", panel, ["內部權益有效，網站可用性待確認。不需再次付款或簽署。", "負責 資訊維運"], {
      controls: { "button:恢復原開通事件": true }, forbid: "付款|收款|簽署|重簽", layout: ["S04.1-website-unknown"] }),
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
    shot("none", drawer, ["無法承接。請退回補正重新約定起始，或作成不承接；不可先開通再補足人員。", "沒有可行的承接安排", capacityBlocked], {
      controls: { "button:確認承接": false, "radio:退回補正": true, "radio:不承接": true },
      checked: ["radio:沒有可行的承接安排"],
      absent: capacityPromises }),
    shot("later", drawer, ["客戶同意新起始的證據 ID", "目前無合格容量，客戶已同意較晚起始", capacityBlocked], {
      controls: { "button:確認承接": false },
      checked: ["radio:目前無合格容量，客戶已同意較晚起始"],
      values: { "text:約定服務起始": "2099-02-01T09:00", "text:客戶同意新起始的證據 ID": "" },
      absent: capacityPromises }),
    shot("consented", drawer, [capacityConsented, "客戶同意新起始的證據 ID"], {
      controls: { "button:確認承接": true },
      checked: ["radio:目前無合格容量，客戶已同意較晚起始"],
      values: { "text:約定服務起始": "2099-02-01T09:00", "text:客戶同意新起始的證據 ID": uid(62) },
      absent: [capacityBlocked],
      exclusive: { text: capacityConsented, forbid: capacityExclusiveForbid } }),
  ], { reads: [paths.review] }),
  denied: spec("S04.2", "無權限", "contract-operator", caseRoute, [
    shot("denied", drawer, ["待授權承接人處理", "財會收款確認不能替代承接"], {
      controls: { [`button:${transfer}`]: true, "button:確認承接": "absent", "button:退回補正": "absent", "button:不承接": "absent",
        "radio:確認承接": "absent", "radio:退回補正": "absent", "radio:不承接": "absent" }, layout: ["S04.2-denied"] }),
  ], { reads: [paths.review] }),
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
      checked: ["radio:單約終止"], absent: ["此客戶沒有其他有效契約權益"], layout: ["S04.3-termination"] }),
  ], { reads: [paths.contract, paths.rights] }),
};

// ---------------------------------------------------------------- judging recorded observations
const named = (controls, key) => {
  const [, kind, label] = key.match(/^(\w+):(.*)$/);
  return controls.filter(row => row.kind === kind && (["button", "link"].includes(kind) ? row.name === label : row.name.startsWith(label)));
};

const exposedText = (seen, text) => {
  const rows = Array.isArray(seen.texts) ? seen.texts.filter(row => row?.text === text) : [];
  return rows.length === 1 && rows[0].exposed === true
    && typeof seen.text === "string" && seen.text.includes(text)
    && typeof seen.page === "string" && seen.page.includes(text);
};

/** Named checks of one image. Every one has to hold. */
export function judge(want, seen, as, route, [width, height]) {
  const checks = {};
  const say = (name, ok) => { checks[name] = Boolean(ok); };
  say(`${width}×${height} zh-TW 臺北時區`, isDeepStrictEqual(seen.viewport, [width, height, 1]) && seen.language === "zh-TW" && seen.lang === "zh-Hant" && seen.zone === "Asia/Taipei");
  say("操作身分 " + as, seen.role === as);
  say("畫面位置 " + route, seen.route === route);
  say("頁面沒有水平捲動", seen.width?.[0] > 0 && seen.width[0] <= seen.width[1]);
  for (const text of want.texts) say("看得到「" + text + "」", exposedText(seen, text));
  for (const text of want.absent) {
    say("沒有「" + text + "」",
      typeof seen.text === "string" && seen.text && !seen.text.includes(text)
      && typeof seen.page === "string" && seen.page && !seen.page.includes(text));
  }
  if (want.exclusive) {
    const { text, forbid } = want.exclusive;
    const cleanOnly = source => {
      if (typeof source !== "string" || !source) return false;
      const parts = source.split(text);
      return parts.length === 2 && forbid.every(phrase => !parts[0].includes(phrase) && !parts[1].includes(phrase));
    };
    say("沒有額外承諾「" + forbid.join("、") + "」", cleanOnly(seen.text) && cleanOnly(seen.page));
  }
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
  if (want.blocking) say("阻塞項為 " + (want.blocking.join("、") || "無"), JSON.stringify(seen.blocking) === JSON.stringify(want.blocking));
  if (want.buttons === 0) say("此區沒有按鈕", seen.controls && !controls.some(row => row.kind !== "link"));
  return checks;
}

// Keep ordering within a resource (not across concurrent requests). A GET alone
// cannot establish which synthetic state the page received.
const layoutImageSet = new Set(layoutImages);
for (const [id, want] of Object.entries(plan)) {
  want.steps = Array.from(operations(id), step => step.name);
  let group = 0, prevWasShot = false;
  want.shotGroups = {};
  for (const step of operations(id)) {
    if (step.shot) {
      if (!prevWasShot) group += 1;
      want.shotGroups[step.shot] = group;
      prevWasShot = true;
    } else {
      prevWasShot = false;
    }
  }
  for (const item of want.shots) {
    for (const image of item.layout) {
      if (!layoutImageSet.has(image)) throw new Error(`unknown layout image ${image} for ${id}:${item.name}`);
    }
  }
  want.reads = [...new Set([paths.progress, ...want.reads])];
  const world = { ...base, ...worlds[id] };
  want.calls = want.reads.flatMap(path => {
    const versions = id === "outage" && path === paths.progress ? [world, { ...world, outage: true }, world]
      : id === "changed" && path === paths.review ? [world, { ...world, review: revised }, { ...world, review: revised }] : [world];
    return versions.map(source => {
      const { status, body } = respond(source, "GET", path);
      return { method: "GET", path, request: null, status, response: body };
    });
  });
}

/** A missing observation is not run, independently for each state and viewport. */
export function evaluate(traces, meta) {
  checkMeta(meta);
  const claims = new Map();
  const owners = new Map();
  return sizes.flatMap(([width, height]) => {
    return Object.entries(plan).map(([id, want]) => {
      const key = `${id}-${width}`, size = `${width}x${height}`;
      const row = { id, size, key, screen: want.screen, state: want.state, status: "not_run", reason: "沒有此狀態的觀察", checks: {}, shots: [], steps: [] };
      const trace = traces[key];
      if (!trace) return row;
      row.steps = Array.isArray(trace.steps) ? trace.steps : [];
      row.shots = Array.isArray(trace.shots) ? trace.shots.map(item => ({ name: item?.name, file: item?.file, sha256: item?.sha256 })) : [];
      if (trace.id !== id || trace.size !== size || !isDeepStrictEqual(trace.meta, meta) || !Array.isArray(trace.toolErrors) || trace.toolErrors.length) {
        return { ...row, status: "tool_error", reason: (Array.isArray(trace.toolErrors) && trace.toolErrors.join(" / ")) || "觀察與狀態不符" };
      }
      const shotErrors = [];
      if (!Array.isArray(trace.shots)) {
        shotErrors.push("缺少截圖清單");
      } else {
        const specByName = new Map(want.shots.map(item => [item.name, item]));
        const saved = new Map();
        for (const item of trace.shots) {
          if (!item || typeof item !== "object") {
            shotErrors.push("無效截圖項目");
            continue;
          }
          const { name, file, sha256 } = item;
          if (typeof name !== "string" || !/^[a-z]+$/.test(name)) {
            shotErrors.push("無效步驟名 " + String(name));
            continue;
          }
          if (typeof file !== "string" || !file) {
            shotErrors.push("缺圖名 " + name);
            continue;
          }
          if (typeof sha256 !== "string" || !/^[a-f0-9]{64}$/.test(sha256)) {
            shotErrors.push("無效摘要 " + file);
            continue;
          }
          const specShot = specByName.get(name);
          const group = want.shotGroups[name] ?? null;
          const allowedShared = new Set((specShot?.layout ?? []).map(image => `layout-${meta.product}/${image}-${width}.png`));
          const own = file === `${key}-${name}.png`;
          const shared = allowedShared.has(file);
          const prior = saved.get(file);
          const dedup = group !== null && prior !== undefined && prior.group === group;
          if (!own && !shared && !dedup) {
            shotErrors.push(prior !== undefined ? `不相容共圖 ${name} 不可沿用 ${file}` : "圖名不符 " + file);
            continue;
          }
          if (dedup && prior.sha256 !== sha256) {
            shotErrors.push("重複圖摘要不符 " + file);
            continue;
          }
          if (claims.has(file) && claims.get(file) !== key) {
            shotErrors.push(`${file} 已是 ${claims.get(file)} 的原件`);
            continue;
          }
          if (owners.has(sha256) && owners.get(sha256) !== file) {
            shotErrors.push(`重複圖摘要 ${file} 與 ${owners.get(sha256)}`);
            continue;
          }
          if (group !== null && !saved.has(file)) saved.set(file, { group, sha256 });
          claims.set(file, key);
          owners.set(sha256, file);
        }
      }
      if (shotErrors.length) {
        return { ...row, status: "tool_error", reason: shotErrors.join("；") };
      }
      const names = want.shots.map(item => item.name);
      row.checks["截圖步驟 " + names.join("、")] = JSON.stringify(trace.shots.map(item => item.name)) === JSON.stringify(names);
      for (const item of want.shots) {
        const seen = trace.shots.find(found => found.name === item.name);
        if (!seen) continue;
        for (const [name, ok] of Object.entries(judge(item, seen, want.as, want.route, [width, height]))) row.checks[item.name + "：" + name] = ok;
      }
      row.checks["沒有送出命令"] = trace.calls.every(call => call.method === "GET");
      row.checks["沒有頁面錯誤"] = !trace.errors.length;
      row.checks["操作與截圖順序"] = isDeepStrictEqual(trace.steps, want.steps);
      const api = trace.calls.filter(call => call.path.startsWith("/api/"));
      row.checks["只有預期的 API"] = api.every(call => want.reads.includes(call.path));
      for (const path of want.reads) {
        const calls = api.filter(call => call.path === path);
        row.checks["讀取 " + path] = isDeepStrictEqual(calls, want.calls.filter(call => call.path === path));
      }
      const missing = Object.keys(row.checks).filter(name => !row.checks[name]);
      row.status = trace.mismatch || missing.length ? "failed" : "passed";
      row.reason = [trace.mismatch && "停在：" + trace.mismatch, ...missing, ...trace.errors].filter(Boolean).join("；");
      return row;
    });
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

// The verifier can enumerate the exact sequence without executing any browser callbacks.
export function* operations(id, page, world) {
  const want = plan[id];
  const dialog = page?.locator(drawer);
  const act = (name, run) => ({ name, run });
  const take = shot => ({ name: "截圖 " + shot, shot });
  yield act(`以 ${want.as} 開啟 #${want.route}`, () => page.goto(`${origin}/admin/?as=${want.as}#${want.route}`));
  const button = (name, root = page) => root.getByRole("button", { name, exact: true });
  const press = (name, root) => act("按「" + name + "」", () => button(name, root).click());
  const pick = name => act("選「" + name + "」", () => dialog.getByLabel(name).check());
  const fill = (name, value) => act("填「" + name + "」" + value, () => dialog.getByLabel(name).fill(value));
  const see = (text, root = page) => act("等到「" + text + "」", () => root.getByText(text, { exact: false }).first().waitFor());
  if (plan[id].route === caseRoute) yield act("等到條件矩陣", () => page.locator(matrix).waitFor());
  else yield act("等到契約可操作", () => button(change).and(page.locator("button:enabled")).waitFor());
  switch (id) {
    case "auto": case "payment":
      yield take("matrix"); yield take("summary"); yield take("panel"); return;
    case "signature":
      yield take("matrix");
      yield press("查詢原簽署");
      yield see("原簽署事件 synthetic-session-1");
      yield take("lookup"); return;
    case "website":
      yield take("matrix"); yield take("notice"); return;
    case "outage":
      yield act("訂閱進度改回 503", () => { world.outage = true; });
      yield press("重新查詢");
      yield see("目前無法確認訂閱進度");
      yield take("unavailable");
      yield act("訂閱進度恢復 200", () => { world.outage = false; });
      yield press("重新查詢");
      yield act("等到條件矩陣", () => page.locator(matrix).waitFor());
      yield take("restored"); return;
  }
  if (plan[id].screen === "S04.2") {
    if (id === "denied") {
      // The operator's drawer is lazy. Subscribe before clicking so a fast response cannot be missed.
      yield act(`按「${decide}」並等到 GET ${paths.review} 200`, () => Promise.all([
        page.waitForResponse(response => response.url() === origin + paths.review
          && response.request().method() === "GET" && response.status() === 200),
        button(decide).click(),
      ]));
      yield act(`等到「${transfer}」可用`, () => button(transfer, dialog).and(dialog.locator("button:enabled")).waitFor());
      yield take("denied");
      return;
    }
    yield press(decide);
    yield act("等到抽屜", () => dialog.waitFor());
    yield see("請先選擇決定", dialog);
    if (id === "undecided") {
      yield take("reason"); yield take("choices"); return;
    }
    if (id === "changed") {
      yield pick("退回補正");
      yield pick("方案或契約條款");
      yield fill("理由代碼", "TERMS_REVIEW");
      yield act("承接資料改為版本 10", () => { world.review = revised; });
      yield press("退回補正", dialog);
      yield see("申辦內容已改變", dialog);
      yield take("conflict"); yield take("kept");
      yield press("重載版本", dialog);
      yield see("版本 10・", dialog);
      yield take("reloaded"); return;
    }
    yield pick("確認承接");
    yield fill("理由代碼", "CAPACITY");
    yield pick("沒有可行的承接安排");
    yield take("none");
    yield pick("目前無合格容量，客戶已同意較晚起始");
    yield fill("約定服務起始", "2099-02-01T09:00");
    yield take("later");
    yield fill("客戶同意新起始的證據 ID", uid(62));
    yield take("consented"); return;
  }
  yield press(change);
  yield act("等到抽屜", () => dialog.waitFor());
  yield see("RESEARCH_ACCESS・契約", dialog);
  if (id === "refund") {
    yield see("原退款 " + refundId, dialog);
    yield take("timeline"); return;
  }
  if (id === "upcoming") { yield take("renewal"); return; }
  if (id === "parallel") {
    yield pick("單約終止");
    yield take("remaining"); return;
  }
  yield press("接續目前期間", dialog);
  yield fill("固定費用", "1500.00");
  yield take("waiting"); yield take("service");
  yield press("取消新價，維持原條件", dialog);
  yield take("cancelled");
}

export async function observeState(trace, browser, dist, out, layout, [width, height]) {
  const { id } = trace, want = plan[id];
  const world = { ...base, ...worlds[id] };
  const context = await browser.newContext({ viewport: { width, height }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
  try {
    const page = await context.newPage();
    await capture(page, trace, want, world, dist, out, layout);
  } finally {
    await context.close();
  }
}

async function capture(page, trace, want, world, dist, out, layout) {
  const key = trace.id + "-" + trace.size.split("x")[0];
  const responses = [];
  const pending = new Map();
  page.on("response", response => {
    const call = pending.get(response.request());
    if (!call) return;
    call.status = response.status();
    responses.push(response.json().then(body => { call.response = body; })
      .catch(error => trace.toolErrors.push(`${call.path}：${error}`)));
  });
  page.setDefaultTimeout(15_000);
  page.on("pageerror", error => trace.errors.push(String(error)));
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    try {
      if (url.origin !== origin) throw new Error("unexpected request " + url.origin);
      if (url.pathname.startsWith("/admin/")) return await route.fulfill({ path: join(dist, url.pathname.slice(7) || "index.html") });
      const reply = respond(world, request.method(), url.pathname);
      // Record the browser's request and returned body, never identity responses or authorization headers.
      if (url.pathname.startsWith("/api/") || request.method() !== "GET") {
        const call = { method: request.method(), path: url.pathname + url.search, request: request.postData(), status: null, response: null };
        trace.calls.push(call);
        pending.set(request, call);
      }
      if (!reply) return await route.abort("connectionreset");
      return await route.fulfill({ status: reply.status, json: reply.body, headers: reply.headers ?? {} });
    } catch (error) {
      trace.toolErrors.push(String(error));
      await route.abort().catch(() => {});
    }
  });
  const take = async name => {
    const target = want.shots.find(item => item.name === name);
    await page.locator(target.scope).waitFor();
    await page.evaluate(() => document.fonts.ready.then(() => true));
    const seen = await page.evaluate(observe, { scope: target.scope, texts: target.texts });
    const image = await page.screenshot(), sha256 = hash(image);
    // Only reuse a semantically compatible layout image, or an earlier shot in the same phase group.
    const width = Number(trace.size.split("x")[0]);
    const allowedShared = new Set((target.layout ?? []).map(image => `layout-${trace.meta.product}/${image}-${width}.png`));
    const group = want.shotGroups[name];
    const kept = layout.find(item => allowedShared.has(item.file) && item.sha256 === sha256)
      ?? trace.shots.find(item => want.shotGroups[item.name] === group && item.sha256 === sha256);
    const file = kept?.file ?? `${key}-${name}.png`;
    if (!kept) writeFileSync(join(out, file), image);
    trace.shots.push({ name, file, sha256, ...seen });
  };
  for (const step of operations(trace.id, page, world)) {
    trace.steps.push(step.name);
    try {
      if (step.shot) await take(step.shot);
      else await step.run();
    } catch (error) {
      if (error?.name === "TimeoutError" && trace.steps.length > 1) trace.mismatch = step.name;
      else trace.toolErrors.push(step.name + "：" + String(error));
      await page.screenshot({ path: join(out, key + "-failure.png") });
      break;
    }
  }
  await Promise.all(responses);
}

async function collect(out, layoutDir) {
  if (process.platform !== "win32" || process.env.GITHUB_ACTIONS !== "true") throw new Error("hosted Windows only");
  const meta = JSON.parse(readFileSync(join(out, "run.json"), "utf8"));
  checkMeta(meta);
  if (basename(layoutDir) !== "layout-" + PRODUCT || meta.run !== process.env.GITHUB_RUN_ID
    || meta.attempt !== process.env.GITHUB_RUN_ATTEMPT || meta.tool !== process.env.TOOL_SHA) throw new Error("hosted identity mismatch");
  const save = (name, value) => writeFileSync(join(out, name + ".json"), JSON.stringify(value, null, 2) + "\n");
  const { chromium } = createRequire(resolve("apps/admin/package.json"))("playwright");
  // The page locale does not reach native date fields. They follow the language of the browser itself.
  const browser = await chromium.launch({ headless: true, channel: "chrome", args: ["--lang=zh-TW"] });
  const layout = (existsSync(layoutDir) ? readdirSync(layoutDir) : []).filter(name => name.endsWith(".png"))
    .map(name => ({ file: basename(layoutDir) + "/" + name, sha256: hash(readFileSync(join(layoutDir, name))) }));
  try {
    const executable = await chromePath(browser);
    save("browser", { meta, os: process.platform, channel: "chrome", executable, version: browser.version() });
    for (const [width, height] of sizes) {
      for (const id of Object.keys(plan)) {
        const trace = { id, size: `${width}x${height}`, meta, steps: [], calls: [], shots: [], errors: [], toolErrors: [], mismatch: "" };
        try {
          await observeState(trace, browser, resolve("apps/admin/dist"), out, layout, [width, height]);
        } catch (error) {
          trace.toolErrors.push(String(error));
        }
        save(`${id}-${width}`, trace);
        console.log(trace.size, id, plan[id].state, trace.mismatch || trace.toolErrors.join(" / ") || "observed");
      }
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
  else if (command === "evaluate") {
    const { traces, meta } = JSON.parse(readFileSync(0, "utf8"));
    process.stdout.write(JSON.stringify(evaluate(traces, meta)));
  }
  else if (command === "answers") process.stdout.write(JSON.stringify(answers()));
  else if (command === "plan") process.stdout.write(JSON.stringify(plan));
  else throw new Error("collect, evaluate, answers or plan");
}
