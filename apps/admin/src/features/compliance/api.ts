export const purposes = { advertisement: "廣告", event: "活動" };
export const audiences = { public: "一般公眾", prospects: "潛在客戶", members: "會員" };
export const channels = { website: "網站", email: "電子郵件", social: "社群", event: "活動現場", print: "印刷品" };
export const services = {
  existing_services: "既有服務",
  model_signal_subscription: "模型組合訊號訂閱",
  dedicated_member_portfolio: "親帶會員專屬 Portfolio",
};
export const documents = { business_plan_v25: "營業計畫 v25", internal_control: "內部管理制度", contract: "服務契約", disclosure: "對客揭露" };
export const states = {
  draft: "草稿", submitted: "待法遵覆核", returned: "退回補正", approved: "合成核准",
  superseded: "已被新版取代", withdrawn: "已撤回",
};
export type Evidence = { asset_id: string; sha256: string; label: string };
export type Decision = { decision: "approve" | "return" | "withdraw"; actor_id: string; at: string; reason: string; evidence: Evidence };
type Revision = { revision: number; revision_sha256: string; state: keyof typeof states; created_at: string; created_by: string; effective_at: string | null };
export type Variant = Revision & {
  title: string; purpose: keyof typeof purposes; audience: keyof typeof audiences;
  channel: keyof typeof channels; service_scope: keyof typeof services; source_ref: string;
  content: string; content_evidence: Evidence; submitted_at: string | null; decisions: Decision[];
};
export type Use = Pick<Variant, "revision" | "revision_sha256" | "purpose" | "audience" | "channel" | "source_ref"> & {
  id: string; placement_ref: string; used_at: string; actor_id: string; evidence: Evidence; approval_evidence: Evidence;
  policy_versions: Array<{ document: keyof typeof documents; revision: number; revision_sha256: string }>;
  cost_twd_cents: number; opportunities: number; conversions: number; mode: "synthetic";
};
export type Material = {
  created_at: string; updated_at: string;
  id: string; tenant_id: string; created_by: string; version: number; effective_revision: number | null; versions: Variant[]; uses: Use[]; allowed_actions: string[];
  metrics_by_source: Array<{
    source_ref: string; uses: number; first_used_at: string; last_used_at: string; cost_twd_cents: number;
    opportunities: number; conversions: number; conversion_rate_bps: number | null; cost_per_conversion_twd_cents: number | null;
  }>;
};
export type Queue = {
  items: Array<{ id: string; title: string; latest_revision: number; effective_revision: number | null; state: keyof typeof states }>;
  next_cursor: string | null;
};
export type PolicyVersion = Revision & Pick<PolicyLine, "service_scope" | "document"> & {
  change_summary: string; applicability: string; system_impact: string; filing_note: string;
  document_evidence: Evidence; training_evidence: Evidence; filing_receipt: Evidence | null; decision: Decision | null;
};
export type PolicyLine = {
  service_scope: Exclude<keyof typeof services, "existing_services">; document: keyof typeof documents;
  baseline_source: string; gap: string; responsible_role: string; company_status: "TBD"; versions: PolicyVersion[];
};
export type PolicyBoard = {
  version: number; lines: PolicyLine[]; allowed_actions: string[];
  service_gates: { items: Array<{
    service_scope: PolicyLine["service_scope"]; company_status: "TBD" | "approved";
    customer_display_allowed: boolean; service_activation_allowed: boolean;
  }> };
};
export function target(row: Revision) {
  return { revision: row.revision, revision_sha256: row.revision_sha256 };
}

const problems: Record<string, string> = {
  AUTHENTICATION_REQUIRED: "請選擇有權限的身分。",
  AUTHORIZATION_DENIED: "目前身分沒有此操作權限。",
  STALE_AGGREGATE_VERSION: "資料已被其他作業更新，請重讀並核對版本。",
  COMPLIANCE_POLICY_REVIEW_REQUIRED: "須先完成此服務四類制度的合成覆核。",
  COMPLIANCE_EFFECTIVE_VERSION_REQUIRED: "只有目前有效的核准版本可使用。",
  COMPLIANCE_USE_EVIDENCE_REUSED: "已存在相同使用證據，請核對使用紀錄。",
  COMPLIANCE_EVIDENCE_UNAVAILABLE: "找不到可使用的合成證據，請確認資料分級。",
  COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE: "合成證據服務目前不可用。",
};
export class ComplianceError extends Error {
  constructor(readonly status: number, readonly code: string, readonly reference: string) {
    const message = problems[code] ?? `無法完成操作（HTTP ${status}）`;
    super(reference ? `${message}（${reference}）` : message);
  }
}

export function denied(error: unknown): error is ComplianceError {
  return error instanceof ComplianceError && [401, 403, 404].includes(error.status);
}

async function unpack<T>(response: Response): Promise<T> {
  const value = await response.json().catch(() => null);
  if (response.ok && response.status !== 202 && value !== null) return value as T;
  // A proxy can return an empty/non-JSON 412 or 403. Keep the HTTP status,
  // and never display raw transport errors or a server's request echo.
  throw new ComplianceError(response.status, value?.code ?? "",
    response.headers.get("X-Correlation-Id") ?? value?.correlation_id ?? "");
}

// Local consumer of the DEV-4 proposal. There is no registered HTTP lookup yet.
export type Operation =
  | "create_compliance_material" | "revise_compliance_material" | "submit_compliance_material"
  | "decide_compliance_material" | "record_compliance_material_use"
  | "propose_compliance_policy" | "decide_compliance_policy";
type Principal = Readonly<{ actor: string; tenant: string }>;
type Lookup = {
  operation: Operation; aggregate_id: string; expected_version: number; idempotency_key: string;
  payload: Record<string, string | number | null>;
};
type Receipt = {
  kind: "accepted";
  command: Omit<Lookup, "payload"> & {
    name: string; aggregate_type: string; tenant_id: string; actor_id: string;
    command_fingerprint: string; fingerprint_basis: "canonical_command_json";
  };
  receipt: { aggregate_id: string; aggregate_version: number; event_ids: string[]; replayed: true };
  result: Material | PolicyBoard;
};
export type AcceptedReceipt = {
  kind: "accepted"; path: string; version: number;
  verifyCurrent: (current: Material | PolicyBoard) => Promise<boolean>;
};
type LookupResult = { kind: "unknown" } | AcceptedReceipt;
const unknown = { kind: "unknown" } as const;
const uuid = (value: unknown): value is string => typeof value === "string"
  && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(value);
const hex = (bytes: Uint8Array) => Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
const digest = (value: unknown) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
const evidence = (item?: Evidence) => !!item && uuid(item.asset_id) && digest(item.sha256)
  && typeof item.label === "string" && !!item.label.trim();

// Match service.py::_recorded_at. Python omits zero microseconds. Round-trip
// only whole seconds so Date cannot normalize invalid days or truncate evidence.
function recorded(value: unknown) {
  if (typeof value !== "string" || value.startsWith("0000")) return false;
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{6}))?Z$/.exec(value);
  if (!match || match[2] === "000000") return false;
  const seconds = new Date(match[1] + "Z");
  return Number.isFinite(seconds.getTime()) && seconds.toISOString() === match[1] + ".000Z";
}

function completeRevision(row: Revision) {
  return Number.isSafeInteger(row?.revision) && row.revision > 0 && digest(row.revision_sha256)
    && uuid(row.created_by) && recorded(row.created_at);
}

function completePolicyReferences(scope: Variant["service_scope"], refs: Use["policy_versions"]) {
  if (!Array.isArray(refs)) return false;
  if (scope === "existing_services") return refs.length === 0;
  const remaining = new Set(Object.keys(documents));
  return Object.hasOwn(services, scope) && refs.every(ref => remaining.delete(ref?.document)
    && Number.isSafeInteger(ref.revision) && ref.revision > 0 && digest(ref.revision_sha256))
    && remaining.size === 0;
}

// The command fingerprint covers the request. The selected revision has its
// own digest over the frozen fields from ComplianceService._revise / _propose.
async function frozenMaterial(row: Variant) {
  const { title, purpose, audience, channel, service_scope, source_ref, revision, content, content_evidence } = row;
  return typeof content === "string" && !!content.trim() && evidence(content_evidence)
    && await sha256(content) === content_evidence.sha256
    && row.revision_sha256 === await canonicalHash({ title, purpose, audience, channel,
      service_scope, source_ref, revision, content_sha256: content_evidence.sha256 });
}

async function frozenPolicy(row: PolicyVersion) {
  const { service_scope, document, change_summary, applicability, system_impact, filing_note,
    revision, document_evidence, training_evidence, filing_receipt } = row;
  return evidence(document_evidence) && evidence(training_evidence)
    && (filing_receipt === null || evidence(filing_receipt))
    && row.revision_sha256 === await canonicalHash({ service_scope, document, change_summary,
      applicability, system_impact, filing_note, revision, document_evidence, training_evidence, filing_receipt });
}

function completeDecision(item: Decision, row: Revision) {
  return uuid(item?.actor_id) && item.actor_id !== row.created_by && recorded(item.at)
    && typeof item.reason === "string" && !!item.reason.trim() && evidence(item.evidence);
}

// _policy_decide replaces an approval only when another revision is approved.
// A newer proposal or return alone leaves the earlier approval in force.
function consistentPolicyStates(rows: PolicyVersion[]) {
  const approved = rows.findLast(row => row.decision?.decision === "approve");
  return rows.every(row => {
    const { decision, state, effective_at } = row;
    if (decision === null) return row === rows.at(-1) && state === "submitted" && effective_at === null;
    if (!completeDecision(decision, row)) return false;
    if (decision.decision === "return") return state === "returned" && effective_at === null;
    return decision.decision === "approve" && effective_at === decision.at
      && state === (row === approved ? "approved" : "superseded");
  });
}

// Each document has its own append-only sequence, independent of the board version.
function policyVersions(view: Material | PolicyBoard, scope: unknown, document: unknown) {
  if (!("lines" in view) || !Array.isArray(view.lines) || !Array.isArray(view.service_gates?.items)) return;
  const lines = view.lines.filter(line => line?.service_scope === scope && line.document === document);
  const rows = lines.length === 1 ? lines[0]?.versions : undefined;
  if (Array.isArray(rows) && rows.every((row, index) => row?.revision === index + 1
      && row.service_scope === scope && row.document === document) && consistentPolicyStates(rows)) return rows;
}

async function policyHistory(view: Material | PolicyBoard, query: Lookup, principal: Principal) {
  const { operation, payload } = query;
  const row = policyVersions(view, payload.service_scope, payload.document)?.at(-1);
  if (!row || !completeRevision(row) || !await frozenPolicy(row)) return;
  if (operation === "propose_compliance_policy") {
    if (row.created_by !== principal.actor || row.decision !== null) return;
  } else if (!row.decision) return;
  return row;
}

// A later return, approval or replacement can change state and append revisions.
// The original revision and any decision already taken must remain in place.
async function retainsPolicy(current: Material | PolicyBoard, saved: PolicyVersion, version: number) {
  const rows = policyVersions(current, saved.service_scope, saved.document);
  const row = rows?.[saved.revision - 1];
  if (!row || (current.version === version && (row.state !== saved.state || rows.length !== saved.revision))
      || row.revision_sha256 !== saved.revision_sha256 || row.created_by !== saved.created_by
      || row.created_at !== saved.created_at || !await frozenPolicy(row)) return false;
  return !saved.decision || (row.effective_at === saved.effective_at
    && canonicalJson(row.decision) === canonicalJson(saved.decision));
}

// Material hashes bind the bytes but omit the attachment ID, label and creator.
// New decisions may be appended without replacing evidence already seen.
export function retainsMaterialRevision(row: Variant | undefined, original: Variant) {
  return !!row && row.revision === original.revision && row.revision_sha256 === original.revision_sha256
    && row.created_by === original.created_by && row.created_at === original.created_at
    && canonicalJson(row.content_evidence) === canonicalJson(original.content_evidence)
    && (!original.submitted_at || row.submitted_at === original.submitted_at)
    && (!original.effective_at || row.effective_at === original.effective_at)
    && Array.isArray(row.decisions) && original.decisions.every((decision, index) =>
      canonicalJson(row.decisions[index]) === canonicalJson(decision));
}

// _revise supersedes an unsubmitted draft. _decide preserves the approval
// and its time on withdrawal, without reactivating an older approval.
function consistentMaterialStates(view: Material) {
  const approved = view.versions.findLast(row => row.decisions?.[0]?.decision === "approve");
  const effective = approved?.decisions.length === 1 ? approved.revision : null;
  return view.effective_revision === effective && view.versions.every(row => {
    const { state, decisions, submitted_at, effective_at } = row;
    const latest = row === view.versions.at(-1);
    if (row.created_by !== view.created_by || !Array.isArray(decisions)
        || !decisions.every(item => completeDecision(item, row))) return false;
    if (submitted_at === null) return !decisions.length && effective_at === null
      && state === (latest ? "draft" : "superseded");
    if (!recorded(submitted_at)) return false;
    if (!decisions.length) return latest && state === "submitted" && effective_at === null;
    const [first, second] = decisions;
    if (first?.decision === "return") return decisions.length === 1 && state === "returned" && effective_at === null;
    if (first?.decision !== "approve" || effective_at !== first.at) return false;
    if (decisions.length === 2) return second?.decision === "withdraw" && state === "withdrawn";
    return decisions.length === 1 && state === (row === approved ? "approved" : "superseded");
  });
}

function materialRevision(view: Material, revision?: number) {
  if (Array.isArray(view.versions) && view.versions.every((row, index) => row?.revision === index + 1)
      && consistentMaterialStates(view))
    return view.versions[(revision ?? view.versions.length) - 1];
}

async function retainsMaterial(current: Material | PolicyBoard, history: Material, saved: Variant, use?: { index: number; record: Use }) {
  // CREATE has no previous owner in the form. completeMaterialHistory already
  // bound this result to the original principal and derived material ID.
  if (!("id" in current) || current.id !== history.id || current.tenant_id !== history.tenant_id
      || current.created_by !== history.created_by) return false;
  const row = materialRevision(current, saved.revision);
  if (!row || !retainsMaterialRevision(row, saved) || !await frozenMaterial(row)) return false;
  if (current.version === history.version && (row.state !== saved.state
      || current.effective_revision !== history.effective_revision || current.versions.length !== history.versions.length
      || current.uses.length !== history.uses.length)) return false;
  return !use || (canonicalJson(current.uses[use.index]) === canonicalJson(use.record)
    && current.uses.filter(entry => entry.id === use.record.id).length === 1);
}

async function completeMaterialHistory(view: Material, row: Variant, query: Lookup, principal: Principal) {
  if (view.id !== query.aggregate_id || view.tenant_id !== principal.tenant
      || !recorded(view.created_at) || !recorded(view.updated_at)
      || !completeRevision(row) || row.created_by !== view.created_by
      || !Array.isArray(row.decisions) || !await frozenMaterial(row)) return false;
  switch (query.operation) {
    case "create_compliance_material":
    case "revise_compliance_material":
      return row.created_at === view.updated_at;
    case "submit_compliance_material":
      return row.submitted_at === view.updated_at;
    case "decide_compliance_material": {
      const record = row.decisions.at(-1);
      return !!record && record.at === view.updated_at && evidence(record.evidence)
        && (record.decision !== "approve" || row.effective_at === record.at);
    }
    case "record_compliance_material_use": {
      const use = view.uses?.at(-1);
      const approval = row.decisions[0];
      return !!use && use.used_at === view.updated_at && evidence(use.evidence)
        && use.id === await uuid5(view.id, "synthetic-use:" + use.evidence.asset_id)
        && view.uses.filter(entry => entry.id === use.id).length === 1
        && row.state === "approved" && approval?.decision === "approve" && evidence(use.approval_evidence)
        && approval.evidence.asset_id === use.approval_evidence.asset_id
        && approval.evidence.sha256 === use.approval_evidence.sha256
        && approval.evidence.label === use.approval_evidence.label
        && completePolicyReferences(row.service_scope, use.policy_versions);
    }
  }
}

// http.py::mutate and service.py::_use bind IDs to the original command.
const materialNamespace = "3243ebd8-dc8b-4f27-a792-0326e2dafcb3";
async function uuid5(namespace: string, value: string) {
  const digits = namespace.replaceAll("-", "");
  const name = new TextEncoder().encode(value);
  const bytes = new Uint8Array(16 + name.length);
  for (let i = 0; i < 16; i++) bytes[i] = parseInt(digits.slice(i * 2, i * 2 + 2), 16);
  bytes.set(name, 16);
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-1", bytes));
  hash[6] = (hash[6]! & 15) | 80;
  hash[8] = (hash[8]! & 63) | 128;
  const id = hex(hash.slice(0, 16));
  return [id.slice(0, 8), id.slice(8, 12), id.slice(12, 16), id.slice(16, 20), id.slice(20)].join("-");
}

async function sha256(value: string) {
  const bytes = new TextEncoder().encode(value);
  return hex(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)));
}

// store.py::command_fingerprint and service.py::_digest sort every object,
// including nested evidence. The contracts use ASCII keys and bounded integers.
function canonicalJson(value: unknown) {
  return JSON.stringify(value, (_, field: unknown) =>
    field && typeof field === "object" && !Array.isArray(field)
      ? Object.fromEntries(Object.entries(field).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0))
      : field);
}

function canonicalHash(value: object) {
  return sha256(canonicalJson(value));
}

// The current shell passes a session-bound fetcher but no tenant or material
// actor. The local adapter models verified identity on authorized GET responses.
// These response headers are pending steward agreement. Never send them back.
const principals = new WeakMap<typeof fetch, Principal>();

export class ComplianceApi {
  constructor(readonly fetcher: typeof fetch) {}

  get principal() { return principals.get(this.fetcher); }

  async get<T>(path: string, signal?: AbortSignal) {
    const response = await this.fetcher(`/api/v1/compliance${path}`, { signal, cache: "no-store" });
    const value = await unpack<T>(response);
    signal?.throwIfAborted();
    const actor = response.headers.get("X-Actor-Id");
    const tenant = response.headers.get("X-Tenant-Id");
    const prior = this.principal;
    if (actor !== null || tenant !== null || prior) {
      if (!uuid(actor) || !uuid(tenant) || (prior && (actor !== prior.actor || tenant !== prior.tenant))
          || (value && typeof value === "object" && "tenant_id" in value && value.tenant_id !== tenant)) {
        throw new ComplianceError(403, "AUTHORIZATION_DENIED", "");
      }
      if (!prior) principals.set(this.fetcher, { actor, tenant });
    }
    return value;
  }

  async lookupReceipt(original: {
    operation: Operation; key: string; version?: number; body: string; materialId?: string; principal?: Principal;
  }, verifyResult: (result: Material | PolicyBoard, actor: string) => boolean, signal: AbortSignal): Promise<LookupResult> {
    const { operation, key, version, body, principal } = original;
    if (!principal || principal !== this.principal) return unknown;
    const policy = operation === "propose_compliance_policy" || operation === "decide_compliance_policy";
    const type = policy ? "compliance_policy" : "compliance_material";
    const id = policy ? principal.tenant : operation === "create_compliance_material"
      ? await uuid5(materialNamespace, `${principal.tenant}:${principal.actor}:${key}`) : original.materialId;
    if (!uuid(id)) return unknown;
    const expected = (version ?? 0) - Number(policy);
    const request: Lookup = { operation, aggregate_id: id, expected_version: expected,
      idempotency_key: key, payload: JSON.parse(body) };
    signal.throwIfAborted();
    const response = await this.fetcher("/api/v1/compliance/command-receipts:lookup", {
      method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", redirect: "error",
      signal, body: JSON.stringify(request),
    });
    if (response.status === 401 || response.status === 403) {
      throw new ComplianceError(response.status, "AUTHORIZATION_DENIED", "");
    }
    // In particular a missing route (404) says nothing about the original key.
    if (response.status !== 200) return unknown;
    const value: Receipt | { kind: "unknown" } = await response.json();
    if (value?.kind !== "accepted") return unknown;
    const { command, receipt, result } = value;
    if (command?.name !== "m14." + operation || command.operation !== operation
        || command.tenant_id !== principal.tenant || command.actor_id !== principal.actor
        || command.aggregate_type !== type || command.aggregate_id !== id
        || command.idempotency_key !== key || command.expected_version !== expected
        || command.fingerprint_basis !== "canonical_command_json"
        || command.command_fingerprint !== await canonicalHash({ name: command.name, aggregate_type: type,
          aggregate_id: id, expected_version: expected, payload: request.payload })
        || receipt?.aggregate_id !== id || receipt.aggregate_version !== expected + 1 || receipt.replayed !== true
        || !Array.isArray(receipt.event_ids) || receipt.event_ids.length !== 1 || !uuid(receipt.event_ids[0])
        || result?.version !== (version ?? 0) + 1 || !Array.isArray(result.allowed_actions) || result.allowed_actions.length) return unknown;
    // Never expose historical grants or gates to the current reader.
    if (policy) {
      const saved = await policyHistory(result, request, principal);
      if (!saved || !verifyResult(result, principal.actor)) return unknown;
      return { kind: "accepted", path: "/policies", version: result.version,
        verifyCurrent: current => retainsPolicy(current, saved, result.version) };
    }
    if (!("id" in result)) return unknown;
    const revision = request.payload.revision;
    const saved = materialRevision(result, typeof revision === "number" ? revision : undefined);
    if (!saved || !await completeMaterialHistory(result, saved, request, principal)
        || !verifyResult(result, principal.actor)) return unknown;
    const use = operation === "record_compliance_material_use"
      ? { index: result.uses.length - 1, record: result.uses.at(-1)! } : undefined;
    return { kind: "accepted", path: "/materials/" + id, version: result.version,
      verifyCurrent: current => retainsMaterial(current, result, saved, use) };
  }

  post<T>(path: string, body: string, key: string, version?: number) {
    const headers: Record<string, string> = { "Content-Type": "application/json", "Idempotency-Key": key };
    if (version !== undefined) headers["If-Match"] = `"${version}"`;
    return this.fetcher(`/api/v1/compliance${path}`, {
      method: "POST", headers, body,
    }).then(unpack<T>);
  }

  async evidence(label: string, content: string) {
    const asset = await this.fetcher("/internal/platform/world/assets", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label, classification: "internal", content }),
    }).then(unpack<Evidence>);
    if (!asset.asset_id || !asset.sha256) throw new Error("COMPLIANCE_EVIDENCE_UNAVAILABLE");
    return asset;
  }
}
