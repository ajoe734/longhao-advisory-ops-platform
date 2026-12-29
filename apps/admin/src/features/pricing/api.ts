import { idempotencyKey } from "../../shell/runtime";
import type { Money } from "../subscriptions/api";

export interface QuoteHead {
  quote_id: string;
  version: number;
  etag: string;
  number: number;
  digest: string;
}

const outcomes = ["sent", "delivered", "read", "unknown", "accepted", "rejected"] as const;
export type Outcome = typeof outcomes[number];
export interface QuoteRead extends QuoteHead {
  review: "approve" | "return" | null;
  reason: string | null;
  withdrawn: boolean;
  receipts: Outcome[];
  status?: QuoteStatus;
  changes?: string[];
  diff?: {field: string; before: string; after: string}[];
  delivery_requested?: boolean;
  customer_reason?: string | null;
  clarifications?: {version: number; evidence_id: string}[];
  application_conditions?: string[];
  contract_impact?: string;
  period_conflict?: {status: string; affected_days?: number};
  returned_fields?: string[];
}

export interface QuoteDocument {
  quote_id: string;
  version: number; // terms number, never the aggregate version
  service_code: string;
  service_scope: string;
  fixed_price: Money;
  billing_interval: "month" | "year" | "one_time";
  relationship: "parallel" | "replace" | "next_term";
  service_start: string;
  service_end: string;
  start_condition: string;
  withdrawal_condition: string;
  valid_from: string;
  valid_until: string;
}

export class QuoteError extends Error {
  constructor(readonly status: number, readonly code: string, readonly reference = "未提供", readonly detail = "") {
    super(code);
  }
}

export const validId = (id: string) => typeof id === "string" &&
  /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id);

export const validVersion = (v: number) => Number.isInteger(v) && v > 0 && v < 2 ** 31;

export function validHead(head: QuoteHead, id: string) {
  return head?.quote_id === id && validVersion(head.version) && head.etag === `"${head.version}"`
    && validVersion(head.number) && head.number <= head.version
    && typeof head.digest === "string" && /^[a-f0-9]{64}$/.test(head.digest);
}

function check(condition: unknown): asserts condition {
  if (!condition) throw new QuoteError(0, "INVALID_QUOTE_RESPONSE");
}

async function request(fetcher: typeof fetch, id: string, suffix: string, init: RequestInit = {}) {
  check(validId(id));
  const response = await fetcher("/api/v1/pricing/quotes/" + id + suffix, {
    method: "GET", cache: "no-store", redirect: "error", credentials: "same-origin", ...init,
  });
  const value = await response.json().catch(() => null);
  if (!response.ok) {
    const ref = response.headers.get("X-Correlation-Id") ?? value?.correlation_id;
    // Only the plan gate's own code is kept. Other details may hold provider text.
    const known = value?.code === "QUOTE_CHANGE_BLOCKED" ? changeBlocks
      : value?.code === "QUOTE_PLAN_BLOCKED" || value?.code === "QUOTE_PREVIEW_UNAVAILABLE" ? planBlocks : {};
    const block = String(value?.detail ?? "").split(":")[0]!;
    throw new QuoteError(response.status, value?.code, validId(ref) ? ref : undefined,
      Object.hasOwn(known, block) ? block : "");
  }
  check(value?.quote_id === id && response.status === (init.method === "POST" && !suffix ? 201 : 200));
  return { value, headers: response.headers };
}

export async function readQuote(fetcher: typeof fetch, id: string, version?: number): Promise<QuoteRead> {
  check(version === undefined || validVersion(version));
  const { value, headers } = await request(fetcher, id, version === undefined ? "" : "?version=" + version);
  const head = { ...value, etag: headers.get("ETag") };
  check(validHead(head, id) && (version === undefined || head.version === version)
    && [null, "approve", "return"].includes(value.review) && typeof value.withdrawn === "boolean"
    && (value.reason === null || typeof value.reason === "string")
    && Array.isArray(value.receipts) && value.receipts.every((r: Outcome) => outcomes.includes(r))
    && (!value.receipts.length || value.review === "approve"));
  const period = value.period_conflict;
  if (period !== undefined) {
    check(period && ["replace", "next_term"].includes(period.relationship) && date(period.service_start)
      && period.fee_impact === "pending_approval");
    const {service_start: start, preceding_service_end: end, affected_start: a, affected_end: b} = period;
    check(period.status === "unknown" ? end === null && a === null && b === null && period.affected_days === null
      : date(end) && date(a) && date(b) && a < b && period.affected_days === (Date.parse(b) - Date.parse(a)) / 86400000
        && (period.status === "break" ? a === end && b === start
          : period.status === "overlap" && a === start && b <= end));
  }
  check((value.delivery_requested === undefined || typeof value.delivery_requested === "boolean")
    && (value.contract_impact === undefined ||
      Object.hasOwn(contractImpacts, value.contract_impact))
    && (value.status === undefined || statuses.includes(value.status))
    && (value.customer_reason == null || typeof value.customer_reason === "string")
    && [value.changes, value.application_conditions, value.returned_fields].every(a => a === undefined ||
      (Array.isArray(a) && a.every(item => typeof item === "string")))
    && (value.diff === undefined || (Array.isArray(value.diff) &&
      value.diff.every((item: {field: string; before: string; after: string}) =>
        [item?.field, item?.before, item?.after].every(v => typeof v === "string"))))
    && (value.clarifications === undefined || (Array.isArray(value.clarifications)
      && value.clarifications.every((c: {version: number; evidence_id: string}) =>
        validVersion(c?.version) && typeof c.evidence_id === "string"))));
  return head;
}

const text = (value: string) => typeof value === "string" && !!value && value.trim() === value;
const reference = (value: string) => text(value) && /^[A-Za-z0-9._:-]{1,128}$/.test(value);
const date = (value: string) => text(value) && /^\d{4}-\d\d-\d\d$/.test(value)
  && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().startsWith(value);
// Python emits UTC ISO instants with up to six fractional digits. Keep microseconds when comparing.
function instant(value: string) {
  if (!text(value) || !date(value.slice(0, 10))) return "";
  const time = /^T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value.slice(10));
  return time ? value.slice(0, 19) + (time[1] ?? "").padEnd(6, "0") : "";
}

export function validDocument(doc: QuoteDocument, id: string, number: number) {
  const price = doc?.fixed_price;
  return doc?.quote_id === id && validVersion(number) && doc.version === number
    && text(doc.service_code) && text(doc.service_scope) && text(doc.start_condition) && text(doc.withdrawal_condition)
    && text(price?.amount) && /^(?:0|[1-9]\d{0,13})(?:\.\d{1,6})?$/.test(price.amount)
    && text(price.currency) && /^[A-Z]{3}$/.test(price.currency)
    && ["month", "year", "one_time"].includes(doc.billing_interval)
    && ["parallel", "replace", "next_term"].includes(doc.relationship)
    && date(doc.service_start) && date(doc.service_end) && doc.service_start < doc.service_end
    && !!instant(doc.valid_from) && instant(doc.valid_from) < instant(doc.valid_until);
}

// Keep a fixed field order for comparisons and exclude internal fields from the preview.
export function publicDocument(value: QuoteDocument): QuoteDocument {
  const { quote_id, version, service_code, service_scope, billing_interval, relationship, service_start,
    service_end, start_condition, withdrawal_condition, valid_from, valid_until } = value;
  const { amount, currency } = value.fixed_price;
  return { quote_id, version, service_code, service_scope, fixed_price: { amount, currency }, billing_interval,
    relationship, service_start, service_end, start_condition, withdrawal_condition, valid_from, valid_until };
}

export async function previewQuote(fetcher: typeof fetch, current: QuoteHead) {
  const { quote_id, number } = current;
  check(validHead(current, quote_id));
  const { value } = await request(fetcher, quote_id, "/preview");
  check(text(value?.customer_id) && validDocument(value, quote_id, number));
  return { recipient: value.customer_id as string, doc: publicDocument(value) };
}

export async function checkAcceptance(fetcher: typeof fetch, current: QuoteHead) {
  const { quote_id, version, etag } = current;
  check(validHead(current, quote_id));
  const { value, headers } = await request(fetcher, quote_id, "/acceptance", { headers: { "If-Match": etag } });
  check(value.version === version && headers.get("ETag") === etag && typeof value.accepted === "boolean");
  const conditions: string[] = value.application_conditions ?? [];
  check(Array.isArray(conditions) && conditions.every(item => typeof item === "string"));
  const { status, application_id: application } = value as { status: QuoteStatus; application_id?: string };
  // The answer and whatever stops it are separate facts. The server sends an application only after checking its terms.
  check(statuses.includes(status) && (status === "accepted") === value.accepted
    && (application === undefined || (value.accepted && validId(application))));
  return { accepted: Boolean(value.accepted), status, conditions, application,
    blocked: typeof value.blocked === "string" ? value.blocked.split(":")[0]! : "" };
}

// Host-provided originals. None of the document, actor, action or outcome is writable in the HTTP body.
export type QuoteWork = { document: QuoteDocument } & (
  | { operation: "create_quote"; opportunity_id: string; terms_ref: string }
  | { operation: "send_quote"; digest: string }
  | { operation: "revise_quote"; terms_ref: string }
  | { operation: "decide_quote"; digest: string; evidence_id: string; action: "approve" | "return" | "withdraw"; reason?: string;
    fields?: string[]; hold?: string }
  | { operation: "receive_quote_receipt"; digest: string; evidence_id: string }
);

const suffixes = { send_quote: "/send", create_quote: "", revise_quote: "/revisions", decide_quote: "/decisions", receive_quote_receipt: "/receipts" };
const statuses = ["delivery_requested", "pending_approval", "scheduled", "awaiting_customer", "internal_simulation", "policy_unavailable",
  "returned", "withdrawn", "expired", "conflict", "accepted", "rejected", "unknown"] as const;
export type QuoteStatus = typeof statuses[number];
export interface QuoteResult extends QuoteHead {
  status: QuoteStatus;
  replayed: boolean;
}

export function validWork(id: string, work: QuoteWork, current?: QuoteHead) {
  if (!validId(id)) return false;
  if (work.operation === "create_quote") {
    return !current && reference(work.opportunity_id) && reference(work.terms_ref) && validDocument(work.document, id, 1);
  }
  if (!current || !validHead(current, id)) return false;
  if (work.operation === "revise_quote") {
    return reference(work.terms_ref) && validDocument(work.document, id, current.number + 1);
  }
  if (work.operation === "send_quote") {
    return work.digest === current.digest && validDocument(work.document, id, current.number);
  }
  return reference(work.evidence_id) && work.digest === current.digest && validDocument(work.document, id, current.number)
    && (work.operation === "receive_quote_receipt" || (work.operation === "decide_quote"
      && (work.action === "approve" ? work.reason === undefined || text(work.reason)
        : ["return", "withdraw"].includes(work.action) && text(work.reason ?? ""))));
}

function references(work: QuoteWork) {
  return JSON.stringify(work.operation === "create_quote" ? { opportunity_id: work.opportunity_id, terms_ref: work.terms_ref }
    : work.operation === "send_quote" ? { digest: work.digest }
    : work.operation === "revise_quote" ? { terms_ref: work.terms_ref } : { evidence_id: work.evidence_id });
}

export function prepareQuote(id: string, work: QuoteWork, current?: QuoteHead) {
  check(validWork(id, work, current));
  return Object.freeze({
    id, operation: work.operation, etag: current?.etag ?? '"0"', version: current?.version ?? 0,
    number: work.document.version, digest: current?.digest,
    // Local comparison only. Retain no references to mutable host objects, including fixed_price.
    document: JSON.stringify(publicDocument(work.document)),
    action: work.operation === "decide_quote" ? work.action : undefined,
    reason: work.operation === "decide_quote" ? work.reason : undefined,
    receiptId: work.operation === "receive_quote_receipt" ? work.evidence_id : undefined,
    key: idempotencyKey(work.operation), body: references(work),
  });
}
export type QuoteRequest = ReturnType<typeof prepareQuote>;

export function matchesTerms(command: QuoteRequest, work: QuoteWork, current: QuoteHead) {
  return command.id === current.quote_id && command.etag === current.etag && command.digest === current.digest
    && command.operation === work.operation && command.number === work.document.version
    && command.document === JSON.stringify(publicDocument(work.document));
}

export function matchesRequest(command: QuoteRequest, work: QuoteWork, current: QuoteHead) {
  return matchesTerms(command, work, current) && command.body === references(work)
    && (work.operation !== "decide_quote" || (command.action === work.action && command.reason === work.reason));
}

function matchesResult(command: QuoteRequest, result: QuoteResult) {
  const { operation, version, digest, action } = command;
  if (operation === "create_quote" || operation === "revise_quote") {
    return result.version === version + 1 && result.digest !== digest
      && (result.status === "pending_approval" || result.status === "internal_simulation");
  }
  if (result.digest !== digest) return false;
  if (operation === "send_quote") return result.version === version + 1 && result.status === "delivery_requested";
  // Duplicate evidence can return the same version with the current time-dependent status.
  if (result.version === version) return true;
  if (result.version !== version + 1) return false;
  if (operation === "receive_quote_receipt") {
    return ["awaiting_customer", "accepted", "rejected", "unknown", "conflict"].includes(result.status);
  }
  if (action === "approve") return result.status === "scheduled" || result.status === "awaiting_customer";
  return result.status === (action === "return" ? "returned" : "withdrawn");
}

export async function submitQuote(fetcher: typeof fetch, command: QuoteRequest): Promise<QuoteResult> {
  const { id, operation, key, body, etag, number } = command;
  const { value, headers } = await request(fetcher, id, suffixes[operation], {
    method: "POST", headers: { "Content-Type": "application/json", "If-Match": etag, "Idempotency-Key": key }, body,
  });
  const result = { ...value, etag: headers.get("ETag") };
  const replayed = headers.get("Idempotency-Replayed");
  check(validHead(result, id) && result.number === number && statuses.includes(result.status)
    && matchesResult(command, result) && (replayed === "true" || replayed === "false"));
  return { ...result, replayed: replayed === "true" };
}

export const planBlocks: Record<string, string> = {
  opportunity_terminal: "原機會已結案，不能再提出新報價",
  contact_restricted: "客戶已拒絕同一服務或設有聯絡限制，請合併重複機會，取得新的有效要求後再提出",
  existing_service: "客戶已有同一服務，調價請改用下期或取代，不得當成新增服務",
  not_found: "找不到此服務的核定方案", not_effective: "方案尚未核准或尚未生效",
  capacity_insufficient: "方案容量不足，已停止新承接", suspended: "方案已暫停新承接",
  superseded: "方案已有新版，請依現行版本修訂", expired: "方案已到期",
  terms_mismatch: "固定條件與核定方案不符，請修訂後重送",
  need_changed: "客戶需求或評估來源已變，請由承辦業務重新評估並送新版本",
  contract_not_effective: "原契約已終止或尚未生效，不能據此提出、送出或承接報價",
  source_unavailable: "容量或方案來源待確認，暫不可承接",
};
/** Why the terms may not change yet. Commands refuse the same cases. */
export const changeBlocks: Record<string, string> = {
  reply_unknown: "回執未知，請先查明原版的交付與同意，不能改價重送或撤回",
  delivery_unknown: "這一版已保留，是否送達待查，查明原件前不能改價重送或撤回",
  accepted_open: "客戶已接受此版，請回原案續辦。撤回、到期或原申辦結束前，不另發新報價",
  application_unknown: "原申辦待查，查明前不能修訂或撤回已接受的報價",
  application_open: "已有申辦引用這份同意，請先在 UC-04 結束原申辦，再提出新條件",
  contract_exists: "正式契約已存在，變更、終止或退款請走 UC-04／UC-16，不能以報價代替",
};
export const contractImpacts: Record<string, string> = {
  contract_review: "已有契約，變更或終止請走 UC-04／UC-16", application_review: "已有申辦進行中",
  application_closed: "原申辦已結束", no_application: "尚無申辦", verify_before_action: "申辦待查，請先核對原申辦與契約",
};
/** Labels of the fixed terms, for differences and returned items. */
const termLabels: Record<string, string> = {
  service_code: "服務代碼", service_scope: "服務內容", offer_version: "方案版本", package_version_id: "契約包版本",
  tax_mapping_version: "稅務對照", amount: "固定費用", currency: "幣別", billing_interval: "計費週期",
  service_start: "服務起日", service_end: "服務迄日", relationship: "與原約關係", start_condition: "開始條件",
  withdrawal_condition: "撤回條件", valid_from: "報價起始", valid_until: "報價截止",
};
export const termLabel = (name: string) => termLabels[name] ?? name;

export const planStates: Record<string, string> = {
  draft: "方案草案", pending_approval: "待核准", returned: "已退回", effective: "可承接", scheduled: "尚未生效",
  suspended: "暫停新承接", capacity_insufficient: "容量不足", expired: "已到期",
  source_unavailable: "容量來源待確認", superseded: "已有新版",
};

export const planActions = {
  create_service_plan: "建立方案草案", edit_service_plan: "更新方案草案", revise_service_plan: "建立修訂版",
  submit_service_plan: "送方案核准", decide_service_plan: "登錄核決原件",
  suspend_service_plan: "暫停新承接", resume_service_plan: "恢復新承接",
};
export type PlanAction = keyof typeof planActions;
export interface PlanSource {
  scope: string;
  id: string;
  version: number;
  operation?: PlanAction;
  reference?: string;
  summary: string;
  target?: PlanTarget; // always present with an operation
}
/** The one version a plan step acts on, which can be older than the newest draft. */
export interface PlanTarget {
  number: number;
  digest: string | null; // null until the content is stored
  name: string;
  offer_version: string | null;
  amount: string | null;
  currency: string | null;
  effective_from: string | null;
  valid_until: string | null;
}
export const validTarget = (row?: PlanTarget) => !!row && validVersion(row.number) && text(row.name)
  && (row.digest === null || /^[a-f0-9]{64}$/.test(row.digest))
  && [row.offer_version, row.amount, row.currency, row.effective_from, row.valid_until].every(item => item === null || text(item));
export interface PlanReply {
  version: number;
  number: number;
  status: string;
  changes?: string[];
  gaps?: string[];
  review?: PlanReview;
  selling?: PlanRelease;
  capacity?: PlanCapacity;
  as_of?: string;
  history: {aggregate_version: number; evidence_id?: string; operation: PlanAction}[];
  terms: PlanTerms;
}
export interface PlanReview {
  actor_id: string;
  decided_at: string;
  reason: string | null;
}
/** One valid reading of one version. The server leaves it out when it expired or belongs to another version. */
export interface PlanCapacity {
  committed: number;
  overloaded: boolean;
  next_available_on: string | null;
  observed_at: string;
  valid_until: string;
}
/** A version with its own conditions, unit and numbers. */
export interface PlanRelease {
  number: number;
  status: string;
  terms: PlanTerms;
  review?: PlanReview;
  capacity?: PlanCapacity;
}
export type PlanTerms = {
    name: string;
    service_scope: string | null;
    frequency: string | null;
    amount: string | null;
    currency: string | null;
    capacity_limit: number | null;
    capacity_unit: string | null;
    capacity_source_ref: string | null;
    effective_from: string | null;
    valid_until: string | null;
    costs?: {category?: string; amount: string; currency: string; source_ref: string; allocation_ref?: string | null}[];
} & Partial<Record<PlanDetail, string | null>>;
/** Conditions S13.1 lists beside the price. Null means the company has not decided. */
export const planDetails = {
  service_hours: "時數", response_scope: "回覆範圍", response_time: "回覆時效", suitability_requirement: "適合度要求",
  required_data: "所需資料", relationship_terms: "與原約關係", contract_start_condition: "契約起始條件",
  payment_condition: "付款條件", activation_condition: "開通條件", consent_method: "客戶同意方式",
  waitlist_rule: "候補規則", suspension_condition: "暫停條件",
};
type PlanDetail = keyof typeof planDetails;
export const costKinds: Record<string, string> = {
  labor: "人工", shared_research: "共用研究分攤", data: "資料", platform: "平台",
};
function validPlanTerms(terms: PlanTerms) {
  return terms && text(terms.name)
    && [terms.service_scope, terms.frequency, terms.amount, terms.currency, terms.capacity_unit,
      terms.capacity_source_ref, terms.effective_from, terms.valid_until,
      ...(Object.keys(planDetails) as PlanDetail[]).map(name => terms[name])].every(item => item == null || text(item))
    && (terms.capacity_limit == null || Number.isInteger(terms.capacity_limit))
    && (terms.costs === undefined || (Array.isArray(terms.costs)
      && terms.costs.every(cost => text(cost?.source_ref) && text(cost.amount) && text(cost.currency))));
}
const validReview = (review?: PlanReview) => review === undefined || (validId(review?.actor_id)
  && text(review.decided_at) && (review.reason === null || text(review.reason)));
function validCapacity(reading?: PlanCapacity) {
  return reading === undefined || (Number.isInteger(reading?.committed) && reading.committed >= 0
    && typeof reading.overloaded === "boolean"
    && (reading.next_available_on === null || date(reading.next_available_on))
    && Date.parse(reading.observed_at) < Date.parse(reading.valid_until));
}
export async function planRequest(fetcher: typeof fetch, source: PlanSource, commandKey?: string): Promise<PlanReply> {
  const write = commandKey !== undefined;
  const { id, operation, reference: ref, version } = source;
  check(validId(id) && text(source.scope) && (version === 0 || validVersion(version)));
  let url = "/api/v1/pricing/plans/" + id;
  const init: RequestInit = { cache: "no-store", credentials: "same-origin", redirect: "error" };
  if (write) {
    check(operation && Object.hasOwn(planActions, operation) && (operation === "create_service_plan") === (version === 0));
    check(commandKey.startsWith(operation + ":") && validId(commandKey.slice(operation.length + 1)));
    const submit = operation === "submit_service_plan";
    check((submit || reference(ref ?? "")) && validTarget(source.target));
    url += "/" + operation;
    init.method = "POST";
    init.headers = { "If-Match": `"${version}"`, "Idempotency-Key": commandKey,
      "Content-Type": "application/json" };
    init.body = JSON.stringify(submit ? {} : /^(create|edit|revise)_/.test(operation) ? { terms_ref: ref } : { evidence_id: ref });
  }
  const response = await fetcher(url, init);
  const value = await response.json().catch(() => null);
  if (!response.ok) throw new QuoteError(response.status, text(value?.code) ? value.code : "PLAN_UNAVAILABLE",
    undefined, value?.code === "PLAN_CHANGE_INVALID" && text(value.detail) ? planConflict(value.detail) : "");
  check(response.status === (write && operation === "create_service_plan" ? 201 : 200)
    && value?.plan_id === id && validVersion(value.version) && response.headers.get("ETag") === `"${value.version}"`
    && text(value.digest) && /^[a-f0-9]{64}$/.test(value.digest)
    && text(value.status) && Object.hasOwn(planStates, value.status) && validVersion(value.number)
    && value.number <= value.version);
  if (write) {
    const replayed = response.headers.get("Idempotency-Replayed");
    // The server must have changed the version the person confirmed.
    check((replayed === "true" || replayed === "false") && value.number === source.target!.number
      && (source.target!.digest === null || value.digest === source.target!.digest)
      && (value.version === version + 1 || (value.version === version && /^(decide|suspend|resume)_/.test(operation!))));
  } else {
    check(validPlanTerms(value.terms) && validCapacity(value.capacity) && Array.isArray(value.history)
      && (value.as_of === undefined || Number.isFinite(Date.parse(value.as_of)))
      && value.history.every((row: PlanReply["history"][number]) => validVersion(row?.aggregate_version)
        && Object.hasOwn(planActions, row.operation) && (row.evidence_id == null || text(row.evidence_id)))
      && [value.changes, value.gaps].every(rows => rows === undefined || (Array.isArray(rows) && rows.every(text)))
      && validReview(value.review) && validReview(value.selling?.review)
      && (value.selling === undefined || (validVersion(value.selling?.number) && value.selling.number < value.number
        && text(value.selling.status) && Object.hasOwn(planStates, value.selling.status)
        && validPlanTerms(value.selling.terms) && validCapacity(value.selling.capacity))));
  }
  return value;
}

const planGaps: Record<string, string> = {
  service: "服務內容", suitability: "適合度", fee: "費用", cost: "成本", capacity: "容量", contract: "契約",
  service_scope: "服務項目", frequency: "頻率", service_hours: "時數", response_scope: "回覆範圍", response_time: "回覆時效",
  suitability_requirement: "適合度要求", required_data: "所需資料", amount: "固定費用", currency: "幣別",
  billing_interval: "計費週期", tax_mapping_version: "稅務對照", capacity_unit: "容量單位", capacity_limit: "承接上限",
  capacity_source_ref: "容量來源", waitlist_rule: "候補規則", suspension_condition: "暫停條件",
  package_version_id: "契約包版本", contract_template_ref: "契約模板", term_months: "服務期間",
  contract_start_condition: "契約起始條件", payment_condition: "付款條件", activation_condition: "開通條件",
  relationship: "與原約關係", relationship_terms: "原約關係條款", consent_method: "客戶同意方式",
  effective_from: "生效日", valid_until: "截止日", "cost.labor": "人工成本", "cost.shared_research": "共用研究成本",
  "cost.shared_research.allocation": "共用研究分攤依據", "cost.data": "資料成本", "cost.platform": "平台成本",
  "approval.fee": "費用核定", "approval.cost": "成本核定", "approval.capacity": "容量核定", "approval.contract": "契約核定",
};
export const planGap = (name: string) => Object.hasOwn(planGaps, name) ? planGaps[name] : "其他欄位";
function planConflict(detail: string) {
  const [code, fields] = detail.split(": ");
  if (code === "effective_date_passed") return "預定生效日已過";
  if (code === "plan_incomplete") return "方案尚缺必要資料" + (fields ? " · " + fields.split(", ").map(planGap).join("、") : "");
  return "";
}

const caseKinds: Record<string, string> = {
  new_subscription: "新申辦", renewal: "續約", upgrade: "升級", retention: "留存", reactivation: "重新啟用",
};
export const caseKind = (kind: string) => caseKinds[kind] ?? "其他";

/** S13.1 to S13.3 context of one opportunity. The server binds every reference in it to this person. */
export interface PricingWorkspaceView {
  opportunity_id: string;
  case: {
    kind: string;
    state: string;
    service_code: string;
    contact_block: string | null;
    active_services: string[];
    preceding_contract: {id: string; state: string; service_start: string | null; service_end: string | null} | null;
    quote_kind: QuoteKind; // decided by the need M10 recorded and the original contract
  };
  plans: (PlanSource & {service_code: string})[] | null;
  assessment: {allowed: false} | {allowed: true; case_id: string; identity_scope: string; revision: string; save: boolean;
    stale: boolean; need_only: boolean} | null; // need_only: the saved assessment no longer applies and none can replace it
  quote: {blocked: string} | QuoteContext | null;
  unavailable: string[];
}
export type QuoteKind = "next_term" | "new_service";
type Limits = {policy?: "approved" | "pending"; band?: {approver: string; exceeds: boolean}};
/** One original the company filed for this case. A refused one belongs to another case, contract or service. */
export type QuoteOption = {kind: QuoteKind} & ({refused: string} | {unchanged: string[]; document: QuoteDocument} | (Limits & {
  work: Extract<QuoteWork, {terms_ref: string}>;
  diff: {field: string; before: string; after: string}[];
}));
export interface QuoteStanding {
  document: QuoteDocument;
  delivery: "queued" | "unconfirmed" | "confirmed" | null;
  valid_from: string;
  valid_until: string;
  receipts: {outcome: Outcome; at: string}[];
  customer_reason: string | null;
  blocked: string | null;
  clarifications: QuoteClarification[];
}
/** A consent that answered another or an ended version. It never counts for the current one. */
export interface QuoteClarification {
  version: number;
  evidence_id: string;
  at: string;
  reason: "superseded" | "withdrawn" | "expired";
  document: QuoteDocument;
}
export interface QuoteContext extends Limits {
  customer_id?: string;
  scope: string;
  quote_id: string;
  actor_type: "human";
  allowed_actions: ("read_quote" | "preview_quote" | "check_accepted_quote" | QuoteWork["operation"])[];
  current?: QuoteHead;
  work?: QuoteWork;
  options?: QuoteOption[];
  returned?: {reason: string; fields: string[]};
  standing?: QuoteStanding;
  hold?: string;
  contract_impact?: string;
  status?: QuoteStatus;
  refused?: boolean;
  application_id?: string | null;
}

const kinds: readonly QuoteKind[] = ["next_term", "new_service"];
const validLimits = ({ policy, band }: Limits) => (policy === undefined || ["approved", "pending"].includes(policy))
  && (band === undefined || (text(band?.approver) && typeof band.exceeds === "boolean"));
const validDiff = (rows: {field: string; before: string; after: string}[]) => Array.isArray(rows)
  && rows.every(row => [row?.field, row?.before, row?.after].every(v => typeof v === "string"));
const validStanding = (row: QuoteStanding, { quote_id, current }: QuoteContext) => !!current
  && validDocument(row?.document, quote_id, current.number) && !!instant(row.valid_from) && !!instant(row.valid_until)
  && [null, "queued", "unconfirmed", "confirmed"].includes(row.delivery)
  && Array.isArray(row.receipts) && row.receipts.every(r => outcomes.includes(r?.outcome) && Number.isFinite(Date.parse(r.at)))
  && [row.customer_reason, row.blocked].every(value => value === null || text(value))
  && Array.isArray(row.clarifications) && row.clarifications.every(item => validVersion(item?.version)
    && text(item.evidence_id) && Number.isFinite(Date.parse(item.at))
    && ["superseded", "withdrawn", "expired"].includes(item.reason)
    && validDocument(item.document, quote_id, item.document?.version) && item.document.version <= current.number);

export async function readWorkspace(fetcher: typeof fetch, id: string, signal: AbortSignal): Promise<PricingWorkspaceView> {
  check(validId(id));
  const response = await fetcher("/api/v1/pricing/workspaces/" + id, {
    method: "GET", cache: "no-store", redirect: "error", credentials: "same-origin", signal,
  });
  const value = await response.json().catch(() => null);
  if (!response.ok) {
    const ref = response.headers.get("X-Correlation-Id") ?? value?.correlation_id;
    throw new QuoteError(response.status, value?.code, validId(ref) ? ref : undefined);
  }
  const { case: item, plans, assessment, quote } = value ?? {};
  const contract = item?.preceding_contract;
  check(value?.opportunity_id === id && [item?.kind, item?.state, item?.service_code].every(text)
    && (item.contact_block === null || text(item.contact_block))
    && Array.isArray(item.active_services) && item.active_services.every(text)
    && (contract === null || (validId(contract?.id) && text(contract.state)
      && [contract.service_start, contract.service_end].every(at => at === null || text(at))))
    && kinds.includes(item.quote_kind)
    && Array.isArray(value.unavailable) && value.unavailable.every(text)
    && (plans === null || (Array.isArray(plans) && plans.every((row: PlanSource & {service_code: string}) =>
      text(row?.scope) && validId(row.id) && text(row.service_code) && text(row.summary)
      && (row.version === 0 || validVersion(row.version))
      && (row.operation === undefined || (Object.hasOwn(planActions, row.operation) && validTarget(row.target))))))
    && (assessment === null || assessment?.allowed === false || (assessment?.allowed === true
      && assessment.case_id === id && text(assessment.identity_scope) && text(assessment.revision)
      && typeof assessment.save === "boolean" && typeof assessment.stale === "boolean"
      && typeof assessment.need_only === "boolean"))
    && (quote === null || text(quote?.blocked) || (text(quote?.scope) && validId(quote.quote_id)
      && (quote.customer_id === undefined || text(quote.customer_id))
      && quote.actor_type === "human" && Array.isArray(quote.allowed_actions)
      && validLimits(quote)
      && (quote.current === undefined || validHead(quote.current, quote.quote_id))
      && (quote.status === undefined || statuses.includes(quote.status))
      && (quote.options === undefined || (Array.isArray(quote.options) && quote.options.every((row: QuoteOption) =>
        kinds.includes(row?.kind) && ("refused" in row ? text(row.refused)
          : "unchanged" in row ? Array.isArray(row.unchanged) && row.unchanged.every(text)
            && !!quote.current && validDocument(row.document, quote.quote_id, quote.current.number + 1)
          : validLimits(row) && validWork(quote.quote_id, row.work, quote.current) && validDiff(row.diff)))))
      && (quote.returned === undefined || (text(quote.returned.reason) && Array.isArray(quote.returned.fields)
        && quote.returned.fields.every(text)))
      && (quote.standing === undefined || validStanding(quote.standing, quote))
      && (quote.hold === undefined || Object.hasOwn(changeBlocks, quote.hold))
      && (quote.contract_impact === undefined || Object.hasOwn(contractImpacts, quote.contract_impact))
      && (quote.application_id == null || validId(quote.application_id)))));
  return value;
}
