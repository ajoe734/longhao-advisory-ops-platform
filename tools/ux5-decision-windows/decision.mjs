// Hosted Windows Edge collector for UX5-DECISION-DEV-12 (S05.1 & S05.2).
// Pure helpers are exported for offline node:test on Linux without Playwright.
import assert from "node:assert/strict";
import { createHash, createHmac, randomBytes, randomUUID } from "node:crypto";
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

export const SCHEMA = "UX5-Decision-Windows/1";
export const EXPECTED_PRODUCT_SHA = "5c92bb0dbfc2e2fd26f251af58ea3d458e212257";
export const EXPECTED_TENANT_ID = "3e624789-e990-5c6b-bf39-82de2afce2c8";
export const VIEWPORT = { width: 1440, height: 900 };
export const INBOX_HASH = "#/research/candidates/decision-inbox";
export const EVENTS_PATH = "/api/v1/decision-events";
export const CASES_PATH = "/api/v1/decision-cases";

export const SCOPES = {
  "s05-1-reviewable": ["S05.1.reviewable"],
  full: [
    "S05.1.reviewable",
    "S05.1.no_todo",
    "S05.1.load_failed",
    "S05.1.event_updated",
    "S05.intake_quarantine_recovery",
    "S05.quarantine_rbac",
    "S05.1.source_conflict",
    "S05.2.source_not_found",
    "S05.2.conflict_resolved",
    "S05.2.awaiting_source",
    "S05.2.source_withdrawn", // MUST remain last
  ],
};

export const VALID_STATUSES = new Set(["passed", "failed", "not_run"]);
export const VALID_INTERACTION_TYPES = new Set(["click", "fill", "select", "keyboard"]);
export const VALID_DEFECT_CLASSES = new Set(["product", "operation", "environment"]);

const HEX40 = /^[0-9a-f]{40}$/;
const HEX64 = /^[0-9a-f]{64}$/;
const SAFE_IMAGE_NAME = /^[A-Za-z0-9._-]+\.png$/;

function nonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function sortKeysDeep(value) {
  if (Array.isArray(value)) return value.map(sortKeysDeep);
  if (value !== null && typeof value === "object") {
    const out = {};
    for (const key of Object.keys(value).sort()) {
      out[key] = sortKeysDeep(value[key]);
    }
    return out;
  }
  return value;
}

// Matches Python modules.pantheon_intake.domain.canonical_hash:
// json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
export function canonicalHash(value) {
  const material = sortKeysDeep(value);
  return sha256Hex(Buffer.from(JSON.stringify(material), "utf8"));
}

export function hasOriginalId(originalIds) {
  if (!originalIds || typeof originalIds !== "object" || Array.isArray(originalIds)) return false;
  return nonEmptyString(originalIds.event_id) || nonEmptyString(originalIds.case_id);
}

export function hasOriginalVersion(originalIds) {
  if (!originalIds || typeof originalIds !== "object" || Array.isArray(originalIds)) return false;
  return Object.entries(originalIds).some(([key, value]) => {
    if (key.endsWith("_version_id")) return false;
    if (key !== "version" && !key.endsWith("_version")) return false;
    return typeof value === "number" && Number.isInteger(value) && value >= 1;
  });
}

export function validateItemRecord(item, expectedIds, images) {
  const errors = [];
  if (!item || typeof item !== "object") return ["item must be an object"];
  if (!nonEmptyString(item.id) || !expectedIds.has(item.id)) {
    return [`unexpected or missing item id: ${String(item.id)}`];
  }
  const id = item.id;
  if (!VALID_STATUSES.has(item.status)) {
    errors.push(`${id}: invalid status ${String(item.status)}`);
  }
  if (!Array.isArray(item.roles_used) || item.roles_used.some(r => !nonEmptyString(r))) {
    errors.push(`${id}: roles_used must be array of non-empty strings`);
  }
  if (!Array.isArray(item.ui_interactions)) {
    errors.push(`${id}: ui_interactions must be array`);
  } else {
    for (const [i, step] of item.ui_interactions.entries()) {
      if (!step || !VALID_INTERACTION_TYPES.has(step.type) || !nonEmptyString(step.target)) {
        errors.push(`${id}: invalid ui_interactions[${i}]`);
      }
    }
  }
  if (!Array.isArray(item.assertions)) {
    errors.push(`${id}: assertions must be array`);
  } else {
    for (const [i, a] of item.assertions.entries()) {
      if (!a || typeof a !== "object") {
        errors.push(`${id}: invalid assertions[${i}]`);
        continue;
      }
      if (typeof a.passed !== "boolean") errors.push(`${id}: assertions[${i}].passed must be boolean`);
      if (a.source !== "dom" && a.source !== "api") errors.push(`${id}: assertions[${i}].source must be dom or api`);
      if (!nonEmptyString(a.expected)) errors.push(`${id}: assertions[${i}].expected missing`);
      if (a.actual == null || String(a.actual).trim() === "") errors.push(`${id}: assertions[${i}].actual missing`);
    }
  }
  if (!Array.isArray(item.viewport_checks)) {
    errors.push(`${id}: viewport_checks must be array`);
  } else {
    for (const [i, vc] of item.viewport_checks.entries()) {
      if (!vc || vc.in_viewport !== true || !nonEmptyString(vc.label)) {
        errors.push(`${id}: invalid viewport_checks[${i}]`);
        continue;
      }
      if (vc.viewport?.width !== VIEWPORT.width || vc.viewport?.height !== VIEWPORT.height) {
        errors.push(`${id}: viewport_checks[${i}] must be 1440x900`);
      }
      const box = vc.box;
      if (!box || box.width <= 0 || box.height <= 0 || box.x < -1 || box.y < -1
        || box.x + box.width > VIEWPORT.width + 1 || box.y + box.height > VIEWPORT.height + 1) {
        errors.push(`${id}: viewport_checks[${i}] box outside 1440x900`);
      }
    }
  }
  if (!Array.isArray(item.http_responses)) {
    errors.push(`${id}: http_responses must be array`);
  } else {
    for (const [i, resp] of item.http_responses.entries()) {
      if (!resp || !nonEmptyString(resp.method) || !nonEmptyString(resp.path)
        || !Number.isInteger(resp.status) || resp.status < 100 || resp.status > 599) {
        errors.push(`${id}: invalid http_responses[${i}]`);
      }
    }
  }
  if (!item.original_ids || typeof item.original_ids !== "object" || Array.isArray(item.original_ids)) {
    errors.push(`${id}: original_ids must be object`);
  }
  const shots = item.screenshots || {};
  const checkShot = (ref, slot) => {
    if (!ref || !SAFE_IMAGE_NAME.test(ref.file || "") || !HEX64.test(ref.sha256 || "")) {
      errors.push(`${id}: invalid screenshot ${slot}`);
      return;
    }
    if (images[ref.file] !== ref.sha256) {
      errors.push(`${id}: screenshot ${slot} digest mismatch`);
    }
  };
  if (shots.before != null) checkShot(shots.before, "before");
  if (shots.after != null) checkShot(shots.after, "after");
  if (shots.failure != null) checkShot(shots.failure, "failure");
  for (const [i, extra] of (shots.extra || []).entries()) checkShot(extra, `extra[${i}]`);

  if (item.status === "passed") {
    if (!item.roles_used?.length) errors.push(`${id}: passed requires roles_used`);
    if (!item.ui_interactions?.length) errors.push(`${id}: passed requires ui_interactions`);
    if (!item.assertions?.length || item.assertions.some(a => a?.passed !== true)) {
      errors.push(`${id}: passed requires all assertions to pass`);
    }
    if (!item.assertions?.some(a => a?.source === "dom")) {
      errors.push(`${id}: passed requires at least one DOM assertion`);
    }
    if (!item.viewport_checks?.length) errors.push(`${id}: passed requires viewport_checks`);
    if (!item.http_responses?.length) errors.push(`${id}: passed requires http_responses`);
    if (!hasOriginalId(item.original_ids)) errors.push(`${id}: passed requires event_id or case_id`);
    if (!hasOriginalVersion(item.original_ids)) errors.push(`${id}: passed requires integer original version`);
    if (!shots.before || !shots.after) errors.push(`${id}: passed requires before and after screenshots`);
  } else if (item.status === "failed") {
    if (!nonEmptyString(item.first_failure_assertion)) errors.push(`${id}: failed requires first_failure_assertion`);
    if (!VALID_DEFECT_CLASSES.has(item.defect_classification)) errors.push(`${id}: invalid defect_classification`);
    if (!shots.before && !shots.after && !shots.failure) errors.push(`${id}: failed requires a screenshot`);
  } else if (item.status === "not_run") {
    if (!nonEmptyString(item.not_run_reason)) errors.push(`${id}: not_run requires not_run_reason`);
    if (!Array.isArray(item.missing_prerequisites) || !item.missing_prerequisites.length) {
      errors.push(`${id}: not_run requires missing_prerequisites`);
    }
  }
  return errors;
}

export function validateEvidenceBundle(bundle, scope) {
  const errors = [];
  const expected = SCOPES[scope];
  if (!expected) return [`unknown scope: ${scope}`];
  if (bundle?.schema !== SCHEMA) errors.push(`unexpected schema: ${String(bundle?.schema)}`);
  if (bundle?.product_sha !== EXPECTED_PRODUCT_SHA) errors.push("wrong product_sha");
  if (!HEX40.test(bundle?.tool_sha || "")) errors.push("invalid tool_sha");
  if (!nonEmptyString(bundle?.run_id)) errors.push("missing run_id");
  if (!nonEmptyString(bundle?.attempt)) errors.push("missing attempt");
  if (!nonEmptyString(bundle?.fixture_session_id)) errors.push("missing fixture_session_id");
  const expectedSet = new Set(expected);
  const seen = new Set();
  for (const item of bundle?.items || []) {
    if (seen.has(item?.id)) errors.push(`duplicate id: ${item.id}`);
    seen.add(item?.id);
    errors.push(...validateItemRecord(item, expectedSet, bundle?.images || {}));
  }
  for (const id of expected) {
    if (!seen.has(id)) errors.push(`missing id: ${id}`);
  }
  return errors;
}

function loadPlaywright(productDir) {
  const load = createRequire(resolve(productDir, "apps/admin/package.json"));
  const pinned = load("./package.json").devDependencies.playwright;
  assert.equal(load("playwright/package.json").version, pinned);
  return load("playwright").chromium;
}

function normalizeText(text) {
  return String(text ?? "").replace(/\s+/g, " ").trim();
}

function writeJsonAtomic(path, data) {
  const tmp = `${path}.tmp`;
  writeFileSync(tmp, JSON.stringify(data, null, 2), "utf8");
  renameSync(tmp, path);
}

async function fetchJson(origin, path, { method = "GET", identity, headers = {}, body } = {}) {
  const reqHeaders = { ...headers };
  if (identity) reqHeaders.Authorization = identity.authorization;
  if (body !== undefined && !reqHeaders["Content-Type"]) reqHeaders["Content-Type"] = "application/json";
  const response = await fetch(origin + path, {
    method,
    headers: reqHeaders,
    body: body === undefined ? undefined : (typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body)),
    redirect: "error",
    signal: AbortSignal.timeout(15000),
  });
  const text = await response.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  return { status: response.status, etag: response.headers.get("etag"), json, text };
}

async function waitReady(origin) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  assert.equal(new URL(origin).origin, origin);
  for (let i = 0; i < 60; i++) {
    const health = await fetchJson(origin, "/health/ready").catch(() => null);
    if (!health || health.status !== 200) {
      await delay(250);
      continue;
    }
    const status = health.json;
    assert.equal(status.status, "ready");
    assert.equal(status.environment, "test");
    assert.equal(status.provider_mode, "synthetic");
    assert.equal(status.loaded_modules, 14);
    const ids = await fetchJson(origin, "/internal/platform/dev-identities");
    assert.equal(ids.status, 200);
    assert.equal(ids.json.tenant_id, EXPECTED_TENANT_ID);
    const byKey = new Map(ids.json.items.map(row => [row.key, row]));
    const analyst = byKey.get("analyst");
    const supervisor = byKey.get("research-supervisor");
    assert.ok(analyst?.roles?.includes("analyst"), "missing analyst persona");
    assert.ok(supervisor?.roles?.includes("research_supervisor"), "missing research-supervisor persona");
    return { analyst, supervisor };
  }
  throw new Error("Synthetic workbench unavailable");
}

async function postDecisionEvent(origin, webhook, event, { rehash = true, key } = {}) {
  const payload = structuredClone(event);
  if (rehash) {
    delete payload.payload_sha256;
    payload.payload_sha256 = canonicalHash(payload);
  }
  const raw = Buffer.from(JSON.stringify(payload), "utf8");
  const timestamp = String(Math.floor(Date.now() / 1000));
  const nonce = randomBytes(16).toString("hex");
  const bodyHash = sha256Hex(raw);
  const material = Buffer.from(`${timestamp}\n${nonce}\nPOST\n${EVENTS_PATH}\n${bodyHash}`, "utf8");
  const signature = createHmac("sha256", webhook.secret).update(material).digest("hex");
  const resp = await fetchJson(origin, EVENTS_PATH, {
    method: "POST",
    body: raw,
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": key || `ux5-dec:${randomUUID()}`,
      "X-Integration-Key-Id": webhook.keyId,
      "X-Webhook-Timestamp": timestamp,
      "X-Webhook-Nonce": nonce,
      "X-Webhook-Signature": signature,
    },
  });
  return { ...resp, payload };
}

async function cloneModelTemplate(origin, analyst) {
  const list = await fetchJson(origin, `${CASES_PATH}?portfolio_kind=model`, { identity: analyst });
  assert.equal(list.status, 200, "list seeded model decision cases failed");
  const seeded = list.json.items[0];
  assert.ok(seeded, "no seeded model decision case found");
  const detail = await fetchJson(origin, `${CASES_PATH}/${seeded.id}`, { identity: analyst });
  assert.equal(detail.status, 200, "get seeded model decision case failed");
  return structuredClone(detail.json.event);
}

async function ensureVisibleInViewport(page, locator, label) {
  await locator.waitFor({ state: "visible" });
  await locator.evaluate(el => el.scrollIntoView({ block: "center", inline: "nearest" }));
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const box = await locator.boundingBox();
  assert.ok(box, `${label}: missing bounding box`);
  assert.ok(
    box.width > 0 && box.height > 0
      && box.x >= -1 && box.y >= -1
      && box.x + box.width <= VIEWPORT.width + 1
      && box.y + box.height <= VIEWPORT.height + 1,
    `${label}: not fully visible in 1440x900 viewport (${JSON.stringify(box)})`,
  );
  return {
    label,
    in_viewport: true,
    viewport: { ...VIEWPORT },
    box: {
      x: Math.round(box.x * 100) / 100,
      y: Math.round(box.y * 100) / 100,
      width: Math.round(box.width * 100) / 100,
      height: Math.round(box.height * 100) / 100,
    },
  };
}

async function captureScreenshot(page, output, images, filename) {
  assert.match(filename, SAFE_IMAGE_NAME);
  const fullPath = join(output, filename);
  const png = await page.screenshot({ path: fullPath });
  const digest = sha256Hex(png);
  images[filename] = digest;
  return { file: filename, sha256: digest };
}

async function openInboxClean(page, origin, roleKey) {
  await page.goto("about:blank");
  const target = `${origin}/admin/?as=${encodeURIComponent(roleKey)}${INBOX_HASH}`;
  const listWait = page.waitForResponse(
    res => new URL(res.url()).pathname === CASES_PATH && res.request().method() === "GET",
  );
  await page.goto(target);
  const listResp = await listWait;
  await page.getByRole("heading", { level: 2, name: "決策收件與事件工作頁" }).waitFor({ state: "visible" });
  const identityValue = await page.locator(".identity select").inputValue();
  assert.equal(identityValue, roleKey, `identity mismatch: expected ${roleKey}, got ${identityValue}`);
  return {
    method: listResp.request().method(),
    path: new URL(listResp.url()).pathname,
    status: listResp.status(),
    etag: listResp.headers()["etag"] ?? null,
    if_match: listResp.request().headers()["if-match"] ?? null,
    body: await listResp.json().catch(() => null),
  };
}

async function recordBrowserResponse(page, trigger, predicate) {
  const responsePromise = page.waitForResponse(predicate);
  await trigger();
  const res = await responsePromise;
  const req = res.request();
  const url = new URL(res.url());
  return {
    method: req.method(),
    path: url.pathname + (url.search || ""),
    status: res.status(),
    if_match: req.headers()["if-match"] ?? null,
    etag: res.headers()["etag"] ?? null,
    body: await res.json().catch(() => null),
  };
}

async function searchInbox(page, query) {
  const box = page.getByRole("searchbox", { name: "搜尋事件" });
  await box.fill(query);
  const resp = await recordBrowserResponse(
    page,
    () => page.getByRole("button", { name: "搜尋" }).click(),
    res => {
      const url = new URL(res.url());
      return url.pathname === CASES_PATH && res.request().method() === "GET"
        && (url.searchParams.get("q") || "") === query.trim();
    },
  );
  return resp;
}

function recordHttp(item, entry) {
  item.http_responses.push({
    method: entry.method,
    path: entry.path,
    status: entry.status,
    ...(entry.if_match !== null && entry.if_match !== undefined ? { if_match: entry.if_match } : {}),
    ...(entry.etag !== null && entry.etag !== undefined ? { etag: entry.etag } : {}),
  });
}

function assertDom(item, description, expected, actual, ok) {
  item.assertions.push({
    source: "dom",
    description,
    expected: String(expected),
    actual: String(actual),
    passed: Boolean(ok),
  });
  assert.ok(ok, `${item.id}: ${description} (expected=${expected}, actual=${actual})`);
}

function assertApi(item, description, expected, actual, ok) {
  item.assertions.push({
    source: "api",
    description,
    expected: String(expected),
    actual: String(actual),
    passed: Boolean(ok),
  });
  assert.ok(ok, `${item.id}: ${description} (expected=${expected}, actual=${actual})`);
}

function newItem(id, rolesUsed = []) {
  return {
    id,
    status: "not_run",
    roles_used: [...rolesUsed],
    ui_interactions: [],
    assertions: [],
    viewport_checks: [],
    http_responses: [],
    original_ids: {},
    screenshots: { before: null, after: null, failure: null, extra: [] },
    first_failure_assertion: null,
    defect_classification: null,
    not_run_reason: null,
    missing_prerequisites: [],
  };
}

async function runItem(ctx, id, roles, fn) {
  const item = newItem(id, roles);
  try {
    await fn(item);
  } catch (error) {
    item.status = "failed";
    item.first_failure_assertion = error?.message || String(error);
    item.defect_classification = error?.defectClassification || "operation";
    try {
      item.screenshots.failure = await captureScreenshot(ctx.page, ctx.output, ctx.images, `${id}-failure.png`);
    } catch {
      // Keep original failure assertion even if page crashed.
    }
    console.error(`[FAIL] ${id}: ${item.first_failure_assertion}`);
  }
  ctx.items.push(item);
  return item;
}

async function readBriefMap(page) {
  return page.locator("dl.decision-brief").evaluate(dl => {
    const map = {};
    for (const dt of dl.querySelectorAll("dt")) {
      const dd = dt.nextElementSibling;
      if (dd && dd.tagName === "DD") {
        map[dt.textContent.trim()] = dd.textContent.replace(/\s+/g, " ").trim();
      }
    }
    return map;
  });
}

async function s05_1_reviewable(ctx, item) {
  const event = structuredClone(ctx.modelTemplate);
  event.event_id = randomUUID();
  event.event_version = 1;
  const intake = await postDecisionEvent(ctx.origin, ctx.webhook, event);
  recordHttp(item, { method: "POST", path: EVENTS_PATH, status: intake.status, if_match: null, etag: intake.etag });
  assertApi(item, "S05.1 intake returns 202 accepted", "202/accepted",
    `${intake.status}/${intake.json?.status}`, intake.status === 202 && intake.json?.status === "accepted");
  const caseId = intake.json.decision_case_id;
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, version: 1 };

  const initialList = await openInboxClean(ctx.page, ctx.origin, "analyst");
  recordHttp(item, initialList);
  const searchResp = await searchInbox(ctx.page, event.event_id);
  recordHttp(item, searchResp);
  item.ui_interactions.push(
    { type: "fill", target: "searchbox:搜尋事件" },
    { type: "click", target: "button:搜尋" },
  );

  const row = ctx.page.locator("tbody tr").filter({ hasText: event.event_id });
  assert.equal(await row.count(), 1, "expected exactly 1 row for fresh model event");
  const rowText = normalizeText(await row.innerText());
  item.viewport_checks.push(await ensureVisibleInViewport(ctx.page, row, "S05.1.reviewable queue row"));
  assertDom(item, "queue row shows event_id and version", `${event.event_id} 來源 v1`, rowText,
    rowText.includes(event.event_id) && rowText.includes("來源 v1"));
  assertDom(item, "queue row shows type, symbol, pending state and next step",
    "模型組合 / 增持 2330 / 待接案 / 分析師接手並檢視研究", rowText,
    rowText.includes("模型組合") && rowText.includes("增持 2330")
      && rowText.includes("待接案") && rowText.includes("分析師接手並檢視研究"));
  item.screenshots.before = await captureScreenshot(ctx.page, ctx.output, ctx.images, "S05.1.reviewable-before.png");

  const openResp = await recordBrowserResponse(
    ctx.page,
    () => row.locator("button.decision-event-link").click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}` && res.request().method() === "GET",
  );
  recordHttp(item, openResp);
  item.ui_interactions.push({ type: "click", target: `button.decision-event-link:${event.event_id}` });
  assertApi(item, "GET detail returns 200 ETag \"1\"", "200/\"1\"",
    `${openResp.status}/${openResp.etag}`, openResp.status === 200 && openResp.etag === '"1"');

  const actionSelect = ctx.page.getByRole("combobox", { name: "選擇操作" });
  await actionSelect.waitFor({ state: "visible" });
  const optionValues = await actionSelect.locator("option").evaluateAll(opts => opts.map(o => o.value));
  const optionLabels = await actionSelect.locator("option").evaluateAll(opts => opts.map(o => o.textContent.trim()));
  assertDom(item, "action dropdown offers take and no publish/sign action", "take present, no publish/sign",
    JSON.stringify({ optionValues, optionLabels }),
    optionValues.includes("take")
      && !optionLabels.some(label => label.includes("簽署") || label.includes("發布") || label.includes("對客交付")));

  await actionSelect.selectOption("take");
  await ctx.page.getByRole("textbox", { name: "操作原因" }).fill("S05.1 可檢視驗證：分析師接手檢視研究（合成）");
  item.ui_interactions.push(
    { type: "select", target: "combobox:選擇操作=take" },
    { type: "fill", target: "textbox:操作原因" },
  );

  const reloadPromise = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}`
      && res.request().method() === "GET"
      && res.headers()["etag"] === '"2"',
  );
  const actResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "確認送出" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  const reloadResp = await reloadPromise;
  item.ui_interactions.push({ type: "click", target: "button:確認送出" });
  recordHttp(item, actResp);
  recordHttp(item, {
    method: reloadResp.request().method(),
    path: new URL(reloadResp.url()).pathname,
    status: reloadResp.status(),
    if_match: reloadResp.request().headers()["if-match"] ?? null,
    etag: reloadResp.headers()["etag"] ?? null,
  });
  assertApi(item, "take sent actual If-Match \"1\" and returned 200 ETag \"2\" v2", "If-Match=\"1\" -> 200/\"2\"/v2",
    `If-Match=${actResp.if_match} -> ${actResp.status}/${actResp.etag}/v${actResp.body?.version}`,
    actResp.if_match === '"1"' && actResp.status === 200 && actResp.etag === '"2"' && actResp.body?.version === 2);
  item.original_ids.version = actResp.body.version;

  const statusNotice = ctx.page.locator('section.decision-detail p[role="status"]').first();
  await statusNotice.waitFor({ state: "visible" });
  const noticeText = normalizeText(await statusNotice.innerText());
  const briefMap = await readBriefMap(ctx.page);
  const legendText = normalizeText(await ctx.page.locator("fieldset.decision-command legend").innerText());
  const postOptions = await ctx.page.getByRole("combobox", { name: "選擇操作" })
    .locator("option").evaluateAll(opts => opts.map(o => o.value));
  item.viewport_checks.push(await ensureVisibleInViewport(ctx.page, statusNotice, "S05.1.reviewable status notice"));
  item.viewport_checks.push(await ensureVisibleInViewport(ctx.page, ctx.page.locator("dl.decision-brief"), "S05.1.reviewable brief"));
  item.viewport_checks.push(await ensureVisibleInViewport(ctx.page, ctx.page.locator("fieldset.decision-command"), "S05.1.reviewable v2 form"));

  assertDom(item, "after take status notice visible", "已更新案件，請查看紀錄。", noticeText,
    noticeText.includes("已更新案件，請查看紀錄。"));
  assertDom(item, "after take brief shows 待選研究 and select_research next step", "待選研究 / 比對可用研究，引用或補研",
    JSON.stringify(briefMap),
    briefMap["狀態"] === "待選研究" && briefMap["下一步"] === "比對可用研究，引用或補研");
  assertDom(item, "after take form shows v2 and research handoff option", "案件 v2 操作 + supplement/link_research",
    `${legendText} / ${JSON.stringify(postOptions)}`,
    legendText.includes("案件 v2 操作") && (postOptions.includes("supplement") || postOptions.includes("link_research")));

  item.screenshots.after = await captureScreenshot(ctx.page, ctx.output, ctx.images, "S05.1.reviewable-after.png");
  item.status = "passed";
  ctx.shared.c1 = { event, caseId, version: 2, etag: '"2"' };
}

async function runBrowser(config) {
  assert.equal(process.platform, "win32", "visible Edge requires win32");
  assert.equal(config.productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.match(config.toolSha, HEX40, "invalid tool SHA");
  assert.ok(Object.hasOwn(SCOPES, config.scope), `unknown scope: ${config.scope}`);

  const chromium = loadPlaywright(config.productDir);
  const identities = await waitReady(config.origin);
  const webhook = {
    keyId: config.webhookKeyId,
    secret: Buffer.from(config.webhookSecretBase64, "base64"),
  };

  const browser = await chromium.launch({
    channel: "msedge",
    headless: false,
    args: ["--no-proxy-server"],
  });
  const context = await browser.newContext({
    viewport: { ...VIEWPORT },
    locale: "zh-TW",
    timezoneId: "Asia/Taipei",
    serviceWorkers: "block",
    acceptDownloads: false,
  });

  const images = {};
  const items = [];
  let browserInfo = null;
  try {
    await context.routeWebSocket("**/*", socket => socket.close());
    await context.route("**/*", async route => {
      const url = new URL(route.request().url());
      if (url.protocol === "about:" || url.origin === config.origin) {
        await route.continue();
      } else {
        await route.abort("blockedbyclient");
      }
    });
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    await page.goto(`${config.origin}/admin/`);
    browserInfo = await page.evaluate(async () => {
      const full = await navigator.userAgentData?.getHighEntropyValues?.(["fullVersionList"]).catch(() => null);
      const edge = full?.fullVersionList?.find(b => b.brand === "Microsoft Edge");
      return {
        brand: edge?.brand ?? "Microsoft Edge",
        version: edge?.version ?? navigator.userAgent,
        viewport: { width: window.innerWidth, height: window.innerHeight },
        locale: navigator.language,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      };
    });

    const modelTemplate = await cloneModelTemplate(config.origin, identities.analyst);
    const ctx = {
      origin: config.origin,
      output: resolve(config.output),
      identities,
      webhook,
      modelTemplate,
      page,
      images,
      items,
      shared: {},
    };

    const handlers = {
      "S05.1.reviewable": ["analyst", s05_1_reviewable],
    };

    for (const id of SCOPES[config.scope]) {
      const spec = handlers[id];
      assert.ok(spec, `handler not implemented for scope item: ${id}`);
      const [roles, fn] = spec;
      await runItem(ctx, id, Array.isArray(roles) ? roles : [roles], item => fn(ctx, item));
    }

    const bundle = {
      schema: SCHEMA,
      product_sha: config.productSha,
      tool_sha: config.toolSha,
      scope: config.scope,
      run_id: config.runId,
      attempt: String(config.attempt),
      fixture_session_id: config.fixtureSessionId,
      browser: browserInfo,
      items,
      images,
    };
    const errors = validateEvidenceBundle(bundle, config.scope);
    if (errors.length) {
      throw new Error(`self-validation failed: ${errors.join("; ")}`);
    }
    writeJsonAtomic(join(resolve(config.output), "decision.json"), bundle);
    if (items.some(i => i.status === "failed")) {
      process.exitCode = 1;
    }
  } finally {
    await context.close();
    await browser.close();
  }
}

async function main(argv) {
  if (argv[0] === "--preflight") {
    const idx = argv.indexOf("--product-dir");
    const productDir = idx >= 0 ? argv[idx + 1] : ".";
    loadPlaywright(productDir);
    return;
  }
  const raw = readFileSync(0, "utf8");
  const config = JSON.parse(raw);
  await runBrowser(config);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).catch(error => {
    console.error("UX5 decision collector error:", error?.stack || error?.message || String(error));
    process.exitCode = 2;
  });
}
