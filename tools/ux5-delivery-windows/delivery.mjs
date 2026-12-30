import { crc32, inflateSync } from "node:zlib";
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve, join } from "node:path";
import { pathToFileURL } from "node:url";

const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const now = "2026-12-01T09:00:00Z", later = "2026-12-01T09:05:00Z";
const operator = ["delivery_operator"], corrector = ["analyst", "analyst_reviewer"];
export const BANNER = "合成畫面，缺正式入口，不計通過";
const LOOKUP = "查詢供應商並對帳", REDRIVE = "重試已確認失敗項", CHECK = "查核原報告連結", CORRECT = "建立更正連結";
const DETAIL = "查看原始回執與對帳", UNKNOWN = "結果未明，僅查詢原交付，不重送";
const reason = "check_original";

// ---- synthetic originals, with every field the pinned service returns ----

let mint = randomUUID; // the reader makes the same originals again with the IDs of a record

// features/publication/types.ts and features/legendflow_delivery/types.ts, required fields.
export const PUBLICATION = ["id", "tenant_id", "version", "created_at", "updated_at", "allowed_actions", "report_version_id",
  "signature_id", "recommendation_version_ids", "bundle_manifest_sha256", "state", "created_from_signature_event_id",
  "audience_snapshot_id", "recipient_count", "published_at", "valid_until", "correction_publication_id", "withdrawal_reason_code"];
export const DELIVERY = ["id", "tenant_id", "version", "created_at", "updated_at", "allowed_actions", "publication_id",
  "customer_id", "channel", "content_sha256", "state", "provider_message_ref", "attempt_count", "accepted_at", "sent_at",
  "delivered_at", "read_at", "read_capability", "last_entitlement_decision_id", "last_error_code"];

function publication(extra) {
  const snapshot = mint();
  return { id: mint(), tenant_id: mint(), version: 3, created_at: now, updated_at: now,
    report_version_id: mint(), signature_id: mint(), recommendation_version_ids: [mint()],
    bundle_manifest_sha256: sha("bundle " + snapshot), state: "published", created_from_signature_event_id: mint(),
    audience_snapshot_id: snapshot, audience: { kind: "research", portfolio_ref: "", rule_version: "synthetic-v1",
      snapshot_sha256: sha("audience " + snapshot), stopped: 0 },
    recipient_count: 2, published_at: now, valid_until: "2027-01-01T00:00:00Z", correction_publication_id: null,
    withdrawal_reason_code: null, ...extra };
}

function delivery(source, extra) {
  return { id: mint(), tenant_id: source.tenant_id, version: 4, created_at: now, updated_at: now,
    publication_id: source.id, customer_id: mint(), channel: "legendflow",
    content_sha256: sha("body " + source.report_version_id), state: "queued", provider_message_ref: null, attempt_count: 1,
    accepted_at: null, sent_at: null, delivered_at: null, read_at: null, read_capability: "unknown",
    last_entitlement_decision_id: mint(), last_error_code: null, purpose: "service",
    entitlement_id: mint(), entitlement_version: 1, replaces_delivery_id: null, receipts: [], ...extra };
}

function delivered(source, extra, read) {
  const row = delivery(source, { state: "delivered", accepted_at: now, sent_at: now, delivered_at: now, ...extra });
  row.provider_message_ref = "synthetic-" + row.id.slice(0, 8);
  if (read) Object.assign(row, { read_at: later, read_capability: "supported" });
  row.receipts = ["delivered", ...read ? ["read"] : []].map(state => ({ id: mint(), event_id: mint(), state,
    occurred_at: state === "read" ? later : now, received_at: state === "read" ? later : now,
    asset_id: mint(), sha256: sha(row.id + state), applied: true }));
  return row;
}

// One publication, the row under test first, and another member's delivered original.
function pair(extra) {
  const source = publication();
  return { publications: [source], deliveries: [delivery(source, extra), delivered(source, {}, true)] };
}
const unknown = () => pair({ state: "unknown", last_error_code: "provider_result_unknown" });
const stopped = code => () => pair({ state: "suppressed", last_error_code: code });

// Two members received the withdrawn original. One notice failed, the other arrived.
function notices() {
  const source = publication({ state: "withdrawn", version: 4, withdrawal_reason_code: "material_error" });
  const originals = [delivered(source), delivered(source)];
  const notice = original => ({ customer_id: original.customer_id, entitlement_id: original.entitlement_id,
    last_entitlement_decision_id: original.last_entitlement_decision_id, replaces_delivery_id: original.id,
    purpose: "withdrawn_notice", content_sha256: sha("notice " + original.id) });
  return { publications: [source], deliveries: [
    delivery(source, { ...notice(originals[0]), state: "failed", attempt_count: 5, last_error_code: "provider_rejected" }),
    delivered(source, notice(originals[1])), ...originals] };
}

// ---- the published contract of the pinned service ----

// publication/service.py _publication_actions, legendflow_delivery/service.py _delivery_actions.
const publicationActions = (row, roles) => [
  ...["published", "partially_failed"].includes(row.state) && roles.includes("analyst_reviewer") ? ["link_publication_correction"] : [],
  ...["published", "partially_failed"].includes(row.state) && roles.some(r => ["analyst_reviewer", "compliance_supervisor"].includes(r))
    ? ["withdraw_publication"] : []];
const deliveryActions = (row, roles) => roles.includes("delivery_operator") &&
  ["unknown", "queued", "accepted", "failed"].includes(row.state) ? ["reconcile_delivery"] : [];

/** Answers one session. Every answer follows from the data and the requests so far, so a record can be replayed. */
export function server(name, data) {
  const { roles, stale } = specs[name];
  const rows = structuredClone(data.deliveries), listed = structuredClone(data.deliveries);
  const problem = (status, code) => [status, { type: "about:blank", title: code, status, code, detail: code,
    correlation_id: "synthetic", retryable: false }];
  const isNotice = row => row.purpose !== "service";
  const page = items => [200, { items, next_cursor: null, as_of: now, total_estimate: items.length }];
  // to_api alone. purpose is not in it, and only list_deliveries adds lineage and receipts.
  const plain = row => ({ ...Object.fromEntries(DELIVERY.map(key => [key, row[key]])), allowed_actions: deliveryActions(row, roles) });
  function view(row, projected) {
    const source = data.publications.find(p => p.id === row.publication_id);
    return { ...plain(row), ...projected || isNotice(row) ? { purpose: row.purpose, report_version_id: source.report_version_id,
      link_check_available: !isNotice(row), publication_state: source.state,
      correction_publication_id: source.correction_publication_id } : {},
    entitlement_id: row.entitlement_id, entitlement_version: row.entitlement_version,
    replaces_delivery_id: row.replaces_delivery_id, receipts: row.receipts };
  }
  return ({ phase, method, path, match }) => {
    const url = new URL(path, "https://synthetic.invalid"), query = url.searchParams;
    const [, , , kind, id, action] = url.pathname.split("/");
    if (method === "GET" && url.pathname === "/health/ready") return [200, { status: "ready",
      modules: ["M08", "M09"].map(module_id => ({ module_id, status: "loaded" })) }];
    if (method === "GET" && url.pathname === "/internal/platform/dev-identities") return [200, { items: [data.actor] }];
    if (!url.pathname.startsWith("/api/v1/")) return problem(404, "not_found");
    if (method === "GET" && kind === "publications" && !action) {
      if (!roles.some(r => ["analyst", "service_agent", "compliance_reviewer"].includes(r))) return problem(403, "forbidden");
      const items = data.publications.map(row => ({ ...row, allowed_actions: publicationActions(row, roles) }));
      if (!id) return page(items);
      const found = items.find(row => row.id === id);
      return found ? [200, found] : problem(404, "resource_not_found");
    }
    if (kind !== "deliveries" || !roles.includes("delivery_operator")) return problem(403, "forbidden");
    if (method === "GET" && !id) {
      const ordered = (stale ? listed : rows).toSorted((a, b) => isNotice(b) - isNotice(a) || (a.id < b.id ? -1 : 1));
      if (!query.has("check_delivery_id")) return page(ordered.map(row => view(row, phase === "synthetic")));
      const row = ordered.find(r => r.id === query.get("check_delivery_id") && r.publication_id === query.get("publication_id"));
      return page(row ? [{ ...view(row, true), link_status: data.link_status }] : []);
    }
    const row = rows.find(r => r.id === id);
    if (method !== "POST" || action !== "reconciliation" || !row) return problem(403, "forbidden");
    if (match !== `"${row.version}"`) return problem(412, "stale_version");
    // The provider still does not know. The query itself is an attempt and a new version.
    Object.assign(row, { version: row.version + 1, attempt_count: row.attempt_count + 1, updated_at: later });
    return [202, plain(row)];
  };
}

const NAMED = ["id", "version", "state", "code", "purpose", "report_version_id", "signature_id", "audience_snapshot_id",
  "link_check_available", "link_status", "replaces_delivery_id", "allowed_actions", "publication_id", "customer_id",
  "attempt_count", "last_error_code", "last_entitlement_decision_id", "withdrawal_reason_code"];
const named = row => Object.fromEntries(NAMED.filter(key => row[key] !== undefined).map(key => [key, row[key]]));
export const brief = body => ({ ...named(body), ...body.items ? { items: body.items.map(named) } : {} });

// ---- the states: who, where, what is read, what must be seen ----

const list = "GET /api/v1/deliveries?limit=50 200", publications = "GET /api/v1/publications?limit=50 200";
const publicationRead = ({ publications: [p] }, status = 200) => `GET /api/v1/publications/${p.id} ${status}`;
const lookup = ({ deliveries: [row] }) => `POST /api/v1/deliveries/${row.id}/reconciliation 202`;
const original = p => [`原發布 ${p.id}`, `受眾快照 ${p.audience_snapshot_id} · 簽章 ${p.signature_id}`];
const listing = p => [`發布版本 ${p.version}`, `簽署 ${p.signature_id}`, `快照 ${p.audience_snapshot_id}`];
const open = row => page => page.locator("tr").filter({ hasText: row.id }).getByRole("button", { name: DETAIL, exact: true }).click();
const button = (page, name) => page.getByRole("button", { name, exact: true });
const beforeQuery = { api: () => [list], controls: { [LOOKUP]: true },
  phrases: ({ deliveries: [row] }) => ["有 1 筆結果未知，請先查原筆", `交付 ${row.id} · v4`, UNKNOWN, LOOKUP],
  async act(page, { deliveries: [row] }) {
    await open(row)(page);
    await page.locator("#m09-reason").fill(reason);
  } };
const query = page => button(page, LOOKUP).click();
const monitor = "/publications/synthetic-id"; // the shell opens the list of UI-17 with this placeholder
const correction = { route: ({ publications: [p] }) => "/publications/" + p.id };
const deliveries = { roles: operator, route: () => "/deliveries" };

// controls: true can be pressed, false is shown but disabled. A button that is not named must be absent.
export const specs = {
  "S08.1-全部成功": { ...deliveries,
    data() {
      const source = publication();
      return { publications: [source], deliveries: [delivered(source, {}, true), delivered(source)] };
    },
    phases: {
      list: { api: () => [list], phrases: () => ["目前清單全部送達，已讀另計", "已送達 2", "已讀回執 1"] },
      detail: { controls: { [LOOKUP]: false }, act: (page, data) => open(data.deliveries[0])(page),
        phrases: ({ deliveries: [row] }) => [`交付 ${row.id} · v4`, ...row.receipts.flatMap(r => [`${r.state} · 已套用`, `回執 ${r.id}`])] },
    } },
  "S08.1-部分未知": { ...deliveries, data: unknown, phases: {
    before: beforeQuery,
    after: { api: data => [lookup(data), list], controls: { [LOOKUP]: false }, act: query,
      phrases: ({ deliveries: [row] }, key) => [`交付 ${row.id} · v5`, "嘗試紀錄 2 次（含查詢）", `原請求 ${key}`,
        "原交付更新為 v5 · 結果未知（待對帳）"] },
  } },
  // The list still answers with the version before the query, as a delayed read would.
  "S08.1-部分未知-舊版重讀": { ...deliveries, data: unknown, stale: true, phases: {
    before: beforeQuery,
    after: { api: data => [lookup(data), list], controls: { [LOOKUP]: false }, act: query,
      phrases: (_, key) => ["等待更新回執", `原請求 ${key}`, "外部處理中", "請等待，勿重送"] },
  } },
  "S08.1-權益不符": { ...deliveries, data: stopped("entitlement_revoked"), phases: {
    detail: { api: () => [list], controls: { [LOOKUP]: false }, act: (page, data) => open(data.deliveries[0])(page),
      phrases: ({ deliveries: [row] }) => ["停止 1", "權益不符", `交付 ${row.id} · v4`, "上次原因 entitlement_revoked",
        "解除後仍須重驗內容時效"] },
  } },
  "S08.1-權益不符-檢查時點": { ...deliveries, data: stopped("entitlement_revoked"),
    missing: { looked: ["檢查時點", "檢查時間"], owner: "UX5-DELIVERY",
      reason: "S08_1 規格要求顯示檢查時點。GET /deliveries 與畫面只有更新時間及權益判定編號，不能代替" },
    phases: {
      detail: { api: () => [list], controls: { [LOOKUP]: false }, act: (page, data) => open(data.deliveries[0])(page),
        phrases: ({ deliveries: [row] }) => [`權益判定 ${row.last_entitlement_decision_id}`, "已停止 · 嘗試紀錄 1 次（含查詢）"] },
    } },
  "S08.1-報告連結不可讀": { ...deliveries, data: stopped("report_not_readable"), phases: {
    detail: { api: () => [list], controls: { [LOOKUP]: false }, act: (page, data) => open(data.deliveries[0])(page),
      phrases: ({ deliveries: [row] }) => ["停止 1", `交付 ${row.id} · v4`, "報告連結不可讀，請修復原版本後再查核"] },
  } },
  "S08.2-修訂待簽": { roles: corrector, route: () => monitor,
    data: () => ({ publications: [publication()], deliveries: [], unsigned: mint() }),
    missing: { looked: ["修訂待簽", "處理中", "停止待送並建立修訂"], owner: "UX5-RESEARCH 簽署接回、UX5-DELIVERY 停止待送",
      reason: "發布件沒有修訂待簽狀態，也沒有原版處理中與未送停止的入口或資料。提示文字只表示有更正權且尚無相符替代件" },
    phases: {
      formal: { api: () => [publications], controls: { 建立更正: true }, phrases: ({ publications: [p] }) => ["已發布", ...listing(p)],
        act: page => page.locator("summary").click() },
      synthetic: { api: data => [publications, publicationRead(data), `GET /api/v1/publications/${data.unsigned} 404`],
        controls: { [CORRECT]: false },
        async act(page, data) {
          await button(page, "建立更正").click();
          await page.locator("#replacement-publication-id").fill(data.unsigned);
          await page.locator("#correction-reason").fill(reason);
          await button(page, "查詢替代發布").click();
        },
        phrases: ({ publications: [p] }) => [...original(p), "修訂待簽時請回研究覆核", "無法讀取替代發布，請核對 ID 與權限"] },
    } },
  "S08.2-修訂待簽-無更正權": { ...correction, roles: ["analyst"],
    data: () => ({ publications: [publication()], deliveries: [] }), phases: {
      denied: { api: data => [publications, publicationRead(data)], controls: { [CORRECT]: false }, absent: ["修訂待簽"],
        phrases: ({ publications: [p] }) => [...original(p), "目前狀態或角色不允許建立更正"] },
    } },
  "S08.2-修訂待簽-無讀取權": { ...correction, roles: ["analyst_reviewer"],
    data: () => ({ publications: [publication()], deliveries: [] }), phases: {
      denied: { api: data => [publications.replace(/200$/, "403"), publicationRead(data, 403)], absent: ["受眾快照", "更正內容"],
        phrases: () => ["無權限", "此發布不存在或不在你的授權範圍"] },
    } },
  "S08.2-撤回完成": { roles: corrector, route: () => monitor,
    data: () => ({ publications: [publication({ state: "withdrawn", version: 4, withdrawal_reason_code: "material_error" })],
      deliveries: [] }), phases: {
      list: { api: () => [publications], controls: { 建立更正: false }, act: page => page.locator("summary").click(),
        phrases: ({ publications: [p] }) => ["已撤回", "理由：material_error", ...listing(p)] },
      detail: { api: data => [publications, publicationRead(data)], controls: { [CORRECT]: false }, absent: ["修訂待簽"],
        act: (page, { publications: [p] }) => page.evaluate(hash => { location.hash = hash; }, "/publications/" + p.id),
        phrases: ({ publications: [p] }) => [...original(p), "撤回完成，舊連結已停止", "請至逐會員交付核對通知回執",
          "目前狀態或角色不允許建立更正"] },
    } },
  "S08.2-通知部分失敗": { ...deliveries, data: notices, phases: {
    failed: { api: () => [list], controls: { [LOOKUP]: true },
      async act(page, { deliveries: [row] }) {
        await open(row)(page);
        await page.locator("#m09-reason").fill(reason);
      },
      phrases: ({ deliveries: [row, , first] }) => ["通知失敗 1 筆", `交付 ${row.id} · v4`, "必要通知，只核對原收件人",
        `通知所指原交付 ${first.id}`, "上次原因 provider_rejected", "尚未收到供應商回呼", LOOKUP] },
    arrived: { controls: { [LOOKUP]: false }, act: (page, data) => open(data.deliveries[1])(page),
      phrases: ({ deliveries: [, row, , second] }) => [`交付 ${row.id} · v4`, `通知所指原交付 ${second.id}`,
        `回執 ${row.receipts[0].id}`] },
    original: { controls: { [LOOKUP]: false }, act: (page, data) => open(data.deliveries[2])(page),
      absent: ["必要通知，只核對原收件人", "通知所指原交付"],
      phrases: ({ deliveries: [, , row] }) => [`交付 ${row.id} · v4`, `回執 ${row.receipts[0].id}`] },
  } },
  "S08.2-舊連結權益不足": { ...deliveries,
    data() {
      const source = publication();
      return { publications: [source], deliveries: [delivered(source), delivered(source, {}, true)], link_status: "not_entitled" };
    },
    missing: { looked: [CHECK, "舊連結權益不足"], owner: "UX5-DELIVERY",
      reason: "screens/research.tsx 只查未篩選清單，GET /deliveries 依約不給一般交付 link_check_available 與 report_version_id，查核按鈕不出現" },
    phases: {
      formal: { api: () => [list], controls: { [LOOKUP]: false }, act: (page, data) => open(data.deliveries[0])(page),
        phrases: ({ deliveries: [row] }) => [`交付 ${row.id} · v4`, "報告版本 未提供"] },
      synthetic: { controls: { [LOOKUP]: false, [CHECK]: true },
        api: ({ deliveries: [row] }) => [list, `GET /api/v1/deliveries?check_delivery_id=${row.id}&publication_id=${row.publication_id} 200`],
        async act(page) {
          await button(page, "更新回執").click();
          await button(page, CHECK).click();
        },
        phrases: ({ deliveries: [row] }) => [`交付 ${row.id} · v4`, CHECK, "舊連結權益不足，請客服核對原契約與歷史保留政策"] },
    } },
};
export const names = Object.keys(specs);

export function fixture(name) {
  const { roles, data } = specs[name];
  return { ...data(), actor: { key: "synthetic", actor_type: "human", actor_id: mint(), label: "合成測試", group: "測試",
    roles, authorization: "synthetic-only" } };
}

const phrasesOf = (name, phase, data, key) =>
  [...phase === "synthetic" ? [BANNER] : [], ...specs[name].phases[phase].phrases(data, key)];

// ---- offline reader ----

function checkPng(png) {
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  assert.equal(png.toString("ascii", 12, 16), "IHDR");
  assert.equal(png.readUInt32BE(16), 1440);
  assert.equal(png.readUInt32BE(20), 900);
  assert.equal(png[24], 8);
  assert.ok([2, 6].includes(png[25]));
  const parts = [];
  for (let offset = 8; offset < png.length;) {
    const end = offset + 8 + png.readUInt32BE(offset);
    const type = png.toString("ascii", offset + 4, offset + 8);
    assert.equal(crc32(png.subarray(offset + 4, end)), png.readUInt32BE(end));
    if (type === "IDAT") parts.push(png.subarray(offset + 8, end));
    offset = end + 4;
    if (type === "IEND") {
      assert.equal(offset, png.length);
      const size = 900 * (1 + 1440 * (png[25] === 2 ? 3 : 4));
      assert.equal(inflateSync(Buffer.concat(parts), { maxOutputLength: size }).length, size);
      return;
    }
  }
  assert.fail("truncated PNG");
}

const plainJson = value => JSON.parse(JSON.stringify(value));

/** What `make` returns, in plain JSON, with every ID it made on the way taken from `next`. */
function minted(make, next) {
  mint = next;
  try {
    return plainJson(make());
  } finally { mint = randomUUID; }
}

/**
 * The record must be what `make` returns with the IDs of the record, each in the place for which it was made.
 * Whatever refers to an original, names it in short or is computed from it follows from these whole IDs.
 */
function checkMade(recorded, make, what) {
  const made = [], ids = new Map();
  const fresh = minted(make, () => (made.push(randomUUID()), made.at(-1)));
  (function meet(one, other) {
    if (made.includes(one)) {
      if (!ids.has(one)) ids.set(one, other);
    } else if (one && typeof one === "object") for (const key of Object.keys(one)) meet(one[key], other?.[key]);
  })(fresh, recorded);
  const found = [...ids.values()];
  assert.ok(found.every(id => /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(id)), what + ": an ID is missing");
  assert.equal(new Set(found).size, found.length, what + ": one ID for two originals");
  let n = 0;
  assert.deepEqual(recorded, minted(make, () => ids.get(made[n++]) ?? randomUUID()), what);
}

/**
 * Throws unless every row, also a red one, is an intact original of this round.
 * Returns the names of the rows that did not pass.
 */
export function validate(record, identity, dir) {
  assert.deepEqual(record.identity, identity);
  assert.deepEqual(record.rows.map(r => r.name), names);
  const pictures = readdirSync(dir).filter(f => f.endsWith(".png")).sort();
  if (record.version === null) {
    // The browser never started. There is nothing to read, and nothing passed.
    for (const r of record.rows)
      assert.deepEqual(r, { name: r.name, identity, status: "not_run", reason: UNOPENED }, r.name + " without a browser");
    assert.deepEqual([record.samples, pictures], [[], []], "evidence without a browser");
    return names;
  }
  assert.match(String(record.version), /^\d+\.\d+\.\d+\.\d+$/);
  const images = new Map(), problems = [];
  for (const r of record.rows) {
    try {
      checkRow(r, record, dir, images);
    } catch (error) { problems.push(r.name + ": " + error.message); }
  }
  const files = record.rows.flatMap(r => (r.shots ?? []).map(shot => shot.file));
  if (JSON.stringify(pictures) !== JSON.stringify([...files].sort()))
    problems.push("picture files differ from the recorded shots");
  try {
    checkSamples(record);
  } catch (error) { problems.push("samples: " + error.message); }
  if (problems.length) throw new Error(problems.join("\n"));
  return record.rows.filter(r => r.status !== "passed").map(r => r.name);
}

const isRed = r => ["failed", "error"].includes(r.status);
const UNOPENED = "Browser or capture unavailable. See browser.log", LAST = "last look: ";
const isApi = x => x.path.startsWith("/api/v1/"), isWrite = x => x.method !== "GET";

/**
 * What the record of one phase lacks. The collector writes this list for the phase in which a row
 * stopped, and the reader draws it up again. So evidence that is gone is told from a page that was wrong.
 */
export function faults(r, phase) {
  const spec = specs[r.name], order = Object.keys(spec.phases), first = phase === order[0];
  const { absent = [], controls = {}, api } = spec.phases[phase];
  const found = [], text = r.texts[phase], shots = r.shots.filter(shot => shot.phase === phase);
  const requests = r.requests.filter(x => x.phase === phase), key = r.requests.find(isWrite)?.key;
  const phrases = phrasesOf(r.name, phase, r.data, key);
  const same = (what, actual, expected) => {
    if (JSON.stringify(actual) !== JSON.stringify(expected)) found.push(`${phase}: ${what} ${JSON.stringify(actual)}`);
  };
  if (first) same("locale", r.locale, "zh-TW");
  same("requests", requests.filter(isApi).map(x => [x.method, x.path, x.status].join(" ")), api?.(r.data) ?? []);
  same("other requests", requests.filter(x => !isApi(x)).map(x => x.path).sort(),
    first ? ["/health/ready", "/internal/platform/dev-identities"] : []);
  for (const x of requests.filter(isWrite)) {
    same("key format of", x.key, /^reconcile_delivery:[0-9a-f-]{36}$/.test(x.key) ? x.key : null);
    same("body", x.body, { reason_code: reason });
  }
  if (typeof text !== "string") found.push(phase + ": no text");
  else {
    same("text lacks", [`（${spec.roles.join(", ")}）`, ...phrases].filter(phrase => !text.includes(phrase)), []);
    same("text has", [...absent, ...first && spec.missing ? spec.missing.looked : []].filter(phrase => text.includes(phrase)), []);
  }
  // What proves the query must not have been on the page before it was sent.
  if (phase === "after") same("already before the query", phrases.filter(phrase => r.texts.before?.includes(phrase)), []);
  if (!shots.some(shot => !shot.same)) found.push(phase + ": no picture of its own");
  for (const shot of shots) same("controls of " + shot.file, shot.controls, controls);
  same("not in any picture", phrases.filter(phrase => !shots.some(shot => shot.visible.includes(phrase))), []);
  return found;
}
const none = found => assert.ok(!found.length, found.join("\n"));

/** Of which round, browser, record and phase a picture is. Written with its digest as it is taken. */
const taken = (r, { file, phase, digest }) => ({ ...r.identity, version: r.version, name: r.name, id: r.id, file, phase, digest });
const UUID = /[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/g;
/** All pictures of a round. The collector prints this when it ends, so browser.log bears witness to browser.json. */
const album = record => sha(JSON.stringify(record.rows.flatMap(r => (r.shots ?? []).map(shot => shot.taken))));

/**
 * The top of the page looks the same as long as only the detail below the fold changes, so one session
 * may take the same picture in two phases. It must say so, and it proves nothing that tells them apart.
 */
function checkRepeats(r, n, images, key) {
  const shot = r.shots[n], repeats = r.shots.slice(0, n).filter(s => s.digest === shot.digest);
  assert.equal(shot.same, repeats[0]?.file, shot.file + " and its earlier picture");
  // Sessions have their own records. Only two that both broke before showing anything look alike.
  const other = images.get(shot.digest);
  assert.ok(!other || other.r === r || [other, { r, shot }].every(x => isRed(x.r) && !x.shot.visible.length),
    shot.file + " repeats " + other?.shot.file);
  if (!other) images.set(shot.digest, { r, shot });
  for (const first of repeats) {
    const at = `${shot.file} repeats ${first.file}: `;
    // Within a phase a further picture shows something new, except the last look at a row that broke.
    assert.ok(first.phase !== shot.phase || isRed(r) && n === r.shots.length - 1, at + "same phase");
    for (const phrase of [...first.visible, ...shot.visible]) for (const { phase, visible } of [first, shot]) {
      assert.ok(r.texts[phase].includes(phrase), at + `${phase} has no ${phrase}`);
      assert.ok(visible.includes(phrase) || !phrasesOf(r.name, phase, r.data, key).includes(phrase), at + "but not " + phrase);
    }
  }
}

function checkRow(r, record, dir, images) {
  const spec = specs[r.name], { missing } = spec;
  assert.deepEqual(r.identity, record.identity);
  assert.ok(["passed", "failed", "error", "not_run"].includes(r.status), "status " + r.status);
  assert.equal(r.version, record.version);
  checkMade(r.data, () => fixture(r.name), "data of the state");
  assert.deepEqual(r.roles, spec.roles);
  assert.equal(r.route, spec.route(r.data));
  assert.equal(r.id, (r.data.deliveries[0] ?? r.data.publications[0]).id);

  // The recorded answers must be the ones this service gives to these requests.
  const answer = server(r.name, r.data), order = Object.keys(spec.phases);
  // A red row names the phase in which it stopped. Up to there it must be as whole as any other.
  const reached = isRed(r) && "stopped" in r ? order.slice(0, order.indexOf(r.stopped) + 1) : order;
  assert.ok(reached.length, "stopped in " + r.stopped);
  for (const [n, x] of r.requests.entries()) {
    assert.ok(reached.includes(x.phase), "request of a phase that was not reached");
    assert.ok(n === 0 || order.indexOf(x.phase) >= order.indexOf(r.requests[n - 1].phase), "order of the requests");
    const [status, body] = answer(x);
    assert.equal(x.status, status, x.path);
    assert.deepEqual(x.response, brief(body), x.path);
  }
  const writes = r.requests.filter(isWrite);
  assert.deepEqual(r.counts, requestCounts(r.requests));
  const key = writes[0]?.key;

  r.shots.forEach((shot, n) => {
    assert.equal(shot.file, shotName(r.name, n, shot.phase));
    const png = readFileSync(join(dir, shot.file));
    assert.equal(sha(png), shot.digest, shot.file);
    checkPng(png);
    assert.deepEqual(shot.taken, taken(r, shot), shot.file + " was taken elsewhere");
    assert.ok(reached.includes(shot.phase) && typeof r.texts[shot.phase] === "string", "phase of " + shot.file);
    assert.ok(Object.values(shot.controls).every(on => typeof on === "boolean"), "controls of " + shot.file);
    assert.ok(n === 0 || order.indexOf(shot.phase) >= order.indexOf(r.shots[n - 1].phase), "order of the pictures");
    const phrases = phrasesOf(r.name, shot.phase, r.data, key);
    assert.ok(shot.visible.every(phrase => phrases.includes(phrase)), shot.file + " shows another text");
    // What had been sent when the picture was taken.
    assert.equal(shot.sent, writes.filter(x => order.indexOf(x.phase) <= order.indexOf(shot.phase)).length, "sent before " + shot.file);
    assert.ok(shot.phase !== "synthetic" || shot.visible.includes(BANNER), "unmarked synthetic picture");
    checkRepeats(r, n, images, key);
  });

  assert.ok(r.errors.every(error => error && typeof error === "string"), "errors");
  assert.ok(Object.keys(r.texts).every(phase => reached.includes(phase)), "text of a phase that was not reached");
  // Every record that a page names is one of this session.
  const own = new Set(JSON.stringify([r.data, writes.map(x => x.key)]).match(UUID));
  for (const [phase, text] of Object.entries(r.texts))
    assert.deepEqual((text.match(UUID) ?? []).filter(id => !own.has(id)), [], `${phase}: text of another session`);
  for (const phase of reached) if (phase !== r.stopped) none(faults(r, phase));
  if (isRed(r)) {
    const isClaim = error => error.startsWith("AssertionError");
    assert.ok(r.status === "failed" ? r.errors.some(isClaim) : !r.errors.every(isClaim), "a red row needs its error");
    assert.deepEqual(r.faults ?? [], "stopped" in r ? faults(r, r.stopped) : [], "faults of the last phase");
    // Without a last text or picture the record says why there is none.
    assert.ok(reached.every(phase => phase in r.texts && r.shots.some(shot => shot.phase === phase))
      || r.errors.some(error => error.startsWith(LAST)), "unexplained gap in the last phase");
    return;
  }
  assert.ok(!("stopped" in r) && !("faults" in r), "stopped, but not red");
  assert.equal(r.status, missing ? "not_run" : "passed");
  assert.deepEqual(r.missing, missing);
  assert.equal(r.reason, missing?.reason);
  assert.deepEqual(r.errors, []);
}

function checkSamples(record) {
  const expected = [false, true].flatMap(complete => refs.map(([name]) => [name, complete]));
  assert.deepEqual(record.samples.map(s => [s.name, s.complete]), expected);
  for (const s of record.samples) {
    assert.deepEqual(s.identity, record.identity);
    assert.equal(s.version, record.version);
    if (s.errors.length) continue;
    assert.deepEqual(s.requests.map(x => `${x.method} ${x.path} ${x.status}`).sort(),
      [list, "GET /health/ready 200", "GET /internal/platform/dev-identities 200"]);
    checkMade(s.requests.map(x => x.response), () => {
      const answer = sample(s.name, refs.find(([name]) => name === s.name)[1], s.complete);
      return s.requests.map(x => brief(answer(x)[1]));
    }, "answers of the sample");
    for (const key of ["client", "content", "left"]) assert.ok(Number.isFinite(s[key]) && s[key] >= 0, key);
    assert.ok(s.client <= s.content && s.left <= s.content - s.client + 1, "scrolled further than the content");
    assert.ok(typeof s.reason === "boolean" && typeof s.query === "boolean");
  }
}

const shotName = (name, n, phase) => name + (phase === "synthetic" ? "-合成" : "") + (n ? "-" + (n + 1) : "") + ".png";

// An assertion that does not hold is a result. Anything else that stops a step
// (timeout, closed page, launch failure) says nothing about the product.
export const statusOf = error => error instanceof assert.AssertionError ? "failed" : "error";

// ---- collector ----

// Runs in the page. True only when the whole phrase is painted in the viewport.
function phraseInView([phrase, scroll]) {
  const holders = [...document.body.querySelectorAll("*")].filter(el => el.textContent.includes(phrase) &&
    ![...el.children].some(child => child.textContent.includes(phrase)));
  for (const el of holders) {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    const at = el.textContent.indexOf(phrase), range = document.createRange();
    let offset = 0;
    for (const node of nodes) {
      const next = offset + node.length;
      if (at >= offset && at < next) range.setStart(node, at - offset);
      if (at + phrase.length > offset && at + phrase.length <= next) range.setEnd(node, at + phrase.length - offset);
      offset = next;
    }
    const rects = () => [...range.getClientRects()].filter(box => box.width && box.height);
    if (!rects().length) continue;
    if (scroll) el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    if (rects().every(box => {
      const x = box.left + box.width / 2, y = box.top + box.height / 2;
      return box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight &&
        el.contains(document.elementFromPoint(x, y));
    })) return true;
  }
  return false;
}

function requestCounts(requests) {
  return { lookups: requests.filter(x => x.method === "POST" && x.path.endsWith("/reconciliation")).length,
    redrives: requests.filter(x => x.path.endsWith("/redrive")).length };
}

const origin = "https://synthetic.invalid";

async function openPage(browser, dist, answer, r) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: "zh-TW", serviceWorkers: "block" });
  page.setDefaultTimeout(8000);
  page.on("pageerror", e => r.errors.push(String(e)));
  await page.route("**/*", async route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    if (url.origin !== origin) {
      r.errors.push("external request blocked");
      return route.abort();
    }
    if (path === "/favicon.ico") return route.fulfill({ status: 204 });
    if (path === "/admin/" || /^\/admin\/assets\/[\w.-]+$/.test(path))
      return route.fulfill({ path: join(dist, path.slice(7) || "index.html") });
    const x = { phase: r.phase, method: req.method(), path: path + url.search, key: req.headers()["idempotency-key"],
      match: req.headers()["if-match"], body: req.postDataJSON() };
    const [status, json] = answer(x);
    r.requests.push({ ...x, status, response: brief(json) });
    return route.fulfill({ status, json, headers: { ETag: '"' + (json.version ?? 1) + '"' } });
  });
  return page;
}

export async function capture(browser, name, identity, dist, dir) {
  const spec = specs[name], data = fixture(name), order = Object.keys(spec.phases);
  const r = { name, identity, version: browser.version(), id: (data.deliveries[0] ?? data.publications[0]).id,
    route: spec.route(data), roles: spec.roles, data, phase: order[0], requests: [], errors: [], texts: {}, shots: [], status: "error" };
  let page;
  const phrases = () => phrasesOf(name, r.phase, data, r.requests.find(x => x.method === "POST")?.key);
  async function shoot() {
    const controls = {}, file = shotName(name, r.shots.length, r.phase);
    const inView = async () => {
      const found = [];
      for (const phrase of phrases()) if (await page.evaluate(phraseInView, [phrase, false])) found.push(phrase);
      return found;
    };
    for (const label of [LOOKUP, REDRIVE, CHECK, CORRECT, "建立更正"])
      if (await button(page, label).count()) controls[label] = await button(page, label).first().isEnabled();
    const sent = r.requests.filter(x => x.method !== "GET").length;
    // The text in view must be the same before and after the picture, or it belongs to another moment.
    let visible = await inView(), png;
    for (let i = 0; ; i++) {
      png = await page.screenshot();
      const after = await inView();
      if (JSON.stringify(after) === JSON.stringify(visible)) break;
      if (i === 5) throw new Error("the page does not settle: " + file);
      visible = after;
    }
    writeFileSync(join(dir, file), png);
    const digest = sha(png), same = r.shots.find(shot => shot.digest === digest)?.file;
    r.shots.push({ file, phase: r.phase, visible, controls, sent, digest, taken: taken(r, { file, phase: r.phase, digest }),
      ...same && { same } });
  }
  const body = async () => (await page.locator("body").innerText()).replace(/\s+/g, " ");
  let expected = 2; // the identity and the readiness of the shell
  try {
    page = await openPage(browser, dist, server(name, data), r);
    await page.goto(origin + "/admin/?as=synthetic#" + r.route);
    r.locale = await page.evaluate(() => navigator.language);
    for (const phase of order) {
      r.phase = phase;
      if (phase === "synthetic") await page.evaluate(text => {
        const bar = document.body.appendChild(document.createElement("div"));
        bar.textContent = text;
        bar.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:9999;padding:6px;text-align:center;background:#a00;color:#fff";
      }, BANNER);
      const { act, api } = spec.phases[phase];
      await act?.(page, data);
      // The read after a command can still be under way when its text already shows.
      expected += api?.(data).length ?? 0;
      for (let i = 0; i < 80 && r.requests.length < expected; i++) await page.waitForTimeout(100);
      for (const phrase of phrases()) await page.getByText(phrase, { exact: false }).first().waitFor();
      r.texts[phase] = await body();
      // First the top of the page with the role and the list, then each phrase still out of view.
      await page.evaluate(() => scrollTo({ top: 0, behavior: "instant" }));
      const first = r.shots.length;
      await shoot();
      for (const phrase of phrases()) {
        if (r.shots.slice(first).some(shot => shot.visible.includes(phrase))) continue;
        assert.ok(await page.evaluate(phraseInView, [phrase, true]), "cannot bring into view: " + phrase);
        await shoot();
      }
      none(faults(r, phase));
    }
    assert.deepEqual(r.errors, []);
    r.status = spec.missing ? "not_run" : "passed";
    if (spec.missing) Object.assign(r, { missing: spec.missing, reason: spec.missing.reason });
  } catch (e) {
    r.errors.push(String(e));
    r.status = statusOf(e);
    try {
      r.texts[r.phase] ??= await body();
      await shoot();
    } catch (error) { r.errors.push(LAST + error); }
    r.stopped = r.phase;
  } finally { await page?.close().catch(() => {}); }
  if (r.stopped) r.faults = faults(r, r.stopped);
  delete r.phase;
  r.counts = requestCounts(r.requests);
  return r;
}

// The samples of the unchanged tests/delivery-monitor-layout.mjs and tests/delivery.mjs, and
// the same samples with the fields the product demands before it offers a command (api.ts
// validTarget and deliveryClient). Facts to attribute the failures of those tests in this
// round. They never replace a result of those tests.
export const refs = [["UAT 未提供", null], ["short", "ref-1"], ["long", "synthetic" + "x".repeat(64)], ["delivery.mjs"]];
export function sample(name, ref, complete) {
  const jsdom = name === "delivery.mjs";
  const row = { id: mint(), publication_id: mint(), customer_id: jsdom ? "aaa" : mint(),
    state: "unknown", channel: "legendflow", version: jsdom ? 4 : 1, allowed_actions: ["reconcile_delivery"],
    last_error_code: "provider_result_unknown", ...!jsdom && { provider_message_ref: ref, attempt_count: 1 },
    ...complete && { tenant_id: mint(), content_sha256: "a".repeat(64) } };
  // The layout sample has an actor_id, delivery.mjs passes nothing but the roles.
  const actor = { key: "synthetic", label: "delivery", roles: operator, group: "test", authorization: "synthetic-only",
    ...(!jsdom || complete) && { actor_id: "delivery" }, ...complete && { actor_type: "human" } };
  return ({ method, path }) => method !== "GET" ? [403, {}] : ({
    "/health/ready": [200, { status: "ready", modules: [{ module_id: "M09", status: "loaded" }] }],
    "/internal/platform/dev-identities": [200, { items: [actor] }],
    "/api/v1/deliveries": [200, { items: [row], as_of: "2026-01-01T00:00:00Z" }],
  })[path.split("?")[0]] ?? [404, {}];
}

async function measure(browser, dist, identity, name, ref, complete) {
  const r = { name, complete, identity, version: browser.version(), requests: [], errors: [] };
  const page = await openPage(browser, dist, sample(name, ref, complete), r);
  try {
    await page.goto(origin + "/admin/?as=synthetic#/deliveries");
    const scroll = page.locator(".m09-table-scroll");
    await scroll.locator("td").first().waitFor();
    await scroll.focus();
    Object.assign(r, await scroll.evaluate(el => ({ client: el.clientWidth, content: el.scrollWidth })));
    await page.keyboard.press("ArrowRight");
    await page.waitForFunction(() => document.querySelector(".m09-table-scroll").scrollLeft > 0,
      null, { timeout: 3000 }).catch(() => {});
    r.left = await scroll.evaluate(el => el.scrollLeft);
    await button(page, DETAIL).click();
    await page.getByRole("heading", { name: "原始回執", exact: true }).waitFor();
    r.reason = await page.locator("#m09-reason").count() === 1;
    if (r.reason) await page.locator("#m09-reason").fill("check original");
    r.query = await button(page, LOOKUP).isEnabled();
  } catch (e) { r.errors.push(String(e)); }
  finally { await page.close(); }
  return r;
}

async function collect(file, identity, dir) {
  assert.equal(process.platform, "win32");
  const admin = resolve("apps/admin"), dist = join(admin, "dist");
  const result = { identity, version: null, samples: [], rows: names.map(name => ({
    name, identity, status: "not_run", reason: UNOPENED,
  })) };
  const save = () => writeFileSync(file, JSON.stringify(result, null, 2));
  save();
  const { chromium } = createRequire(join(admin, "package.json"))("playwright");
  const browser = await chromium.launch({ channel: identity.lane });
  result.version = browser.version();
  try {
    for (const [index, name] of names.entries()) {
      result.rows[index] = await capture(browser, name, identity, dist, dir);
      save();
    }
    for (const complete of [false, true]) for (const [name, ref] of refs)
      result.samples.push(await measure(browser, dist, identity, name, ref, complete));
    save();
  } finally { await browser.close(); }
}

// 0 all rows passed, 1 with the list of red rows on stdout beside the digest of all pictures, 2 when the evidence cannot be
// trusted or the collector stopped, whatever it had already saved. The list is printed last,
// so its absence tells that node itself did not finish.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , mode, dir, raw] = process.argv;
  try {
    const identity = JSON.parse(raw), file = join(dir, "browser.json");
    if (mode === "collect") await collect(file, identity, dir);
    const bytes = readFileSync(file), record = JSON.parse(bytes), red = validate(record, identity, dir);
    console.log(JSON.stringify({ red, pictures: album(record), record: sha(bytes) }));
    process.exitCode = red.length ? 1 : 0;
  } catch (error) {
    console.error(error);
    process.exitCode = 2;
  }
}
