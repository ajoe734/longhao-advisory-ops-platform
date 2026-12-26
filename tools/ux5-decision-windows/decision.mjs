// Hosted Windows Edge collector for UX5-DECISION-DEV-12 (S05.1 & S05.2).
// Pure helpers are exported for offline node:test on Linux without Playwright.
import assert from "node:assert/strict";
import { createHash, createHmac, randomBytes, randomUUID } from "node:crypto";
import { readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

export const SCHEMA = "UX5-Decision-Windows/1";
export const EXPECTED_PRODUCT_SHA = "5af322fbb05a061fa95d67bbf01f0302f9c6b218";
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
export const WITHDRAWAL_TRIGGER_MECHANISM = "tool_serve_source_condition";

const HEX40 = /^[0-9a-f]{40}$/;
const HEX64 = /^[0-9a-f]{64}$/;
const SAFE_IMAGE_NAME = /^[A-Za-z0-9._-]+\.png$/;
const UTC_ISO_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/;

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

function validateSyntheticSourceTrigger(trigger, id, originalIds) {
  const errors = [];
  if (trigger == null) return errors;
  if (typeof trigger !== "object" || Array.isArray(trigger)) {
    return [`${id}: synthetic_source_trigger must be object or null`];
  }
  if (trigger.mechanism !== WITHDRAWAL_TRIGGER_MECHANISM) {
    errors.push(`${id}: synthetic_source_trigger.mechanism must be ${WITHDRAWAL_TRIGGER_MECHANISM}`);
  }
  if (trigger.state !== "withdrawn") {
    errors.push(`${id}: synthetic_source_trigger.state must be withdrawn`);
  }
  if (!nonEmptyString(trigger.event_id) || trigger.event_id !== originalIds?.event_id) {
    errors.push(`${id}: synthetic_source_trigger.event_id must match original_ids.event_id`);
  }
  if (!Number.isInteger(trigger.event_version) || trigger.event_version < 1
    || trigger.event_version !== originalIds?.event_version) {
    errors.push(`${id}: synthetic_source_trigger.event_version must match original_ids.event_version`);
  }
  if (!Number.isInteger(trigger.source_version) || trigger.source_version < 1) {
    errors.push(`${id}: synthetic_source_trigger.source_version must be positive integer`);
  }
  if (typeof trigger.source_time !== "string" || !UTC_ISO_RE.test(trigger.source_time)) {
    errors.push(`${id}: synthetic_source_trigger.source_time must be UTC Z ISO string`);
  }
  if (!nonEmptyString(trigger.closure_operation)) {
    errors.push(`${id}: synthetic_source_trigger.closure_operation missing`);
  }
  if (!nonEmptyString(trigger.note)) {
    errors.push(`${id}: synthetic_source_trigger.note missing`);
  }
  return errors;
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
      if (vc.screenshot !== undefined && (!SAFE_IMAGE_NAME.test(vc.screenshot || "") || !(vc.screenshot in images))) {
        errors.push(`${id}: viewport_checks[${i}].screenshot invalid or missing from images`);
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
  errors.push(...validateSyntheticSourceTrigger(item.synthetic_source_trigger, id, item.original_ids));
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
    if (id === "S05.2.source_withdrawn") {
      if (item.synthetic_source_trigger == null) {
        errors.push(`${id}: passed requires synthetic_source_trigger`);
      }
      if ((item.ui_interactions || []).some(
        step => step && (String(step.target).includes("=decline") || String(step.target).includes("不採用並結案")),
      )) {
        errors.push(`${id}: manual decline cannot substitute for source withdrawal`);
      }
      if (!(item.assertions || []).some(
        a => a?.source === "dom" && (String(a.actual).includes("已撤回") || String(a.actual).includes("來源已撤銷")),
      )) {
        errors.push(`${id}: passed requires DOM assertion for 已撤回 or 來源已撤銷`);
      }
      const has409Action = (item.http_responses || []).some(
        r => r?.method === "POST" && String(r?.path).includes("/actions") && r?.status === 409,
      );
      const acceptedEventPosts = (item.http_responses || []).filter(
        r => r?.method === "POST" && r?.path === EVENTS_PATH && r?.status === 202,
      ).length;
      if (!has409Action && acceptedEventPosts < 2) {
        errors.push(`${id}: passed requires formal closure HTTP evidence (POST /actions 409 or >=2 POST decision-events 202)`);
      }
    } else if (id === "S05.2.awaiting_source") {
      const has200Action = (item.http_responses || []).some(
        r => r?.method === "POST" && String(r?.path).includes("/actions") && r?.status === 200,
      );
      if (!has200Action) {
        errors.push(`${id}: passed requires POST /actions 200 HTTP evidence`);
      }
      const hasUtcDueAssertion = (item.assertions || []).some(
        a => a?.source === "api" && UTC_ISO_RE.test(String(a.actual).trim()),
      );
      if (!hasUtcDueAssertion) {
        errors.push(`${id}: passed requires API assertion proving UTC Z due_at`);
      }
    }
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

function taipeiParts(hoursAhead) {
  const target = new Date(Date.now() + hoursAhead * 3600_000);
  const fmt = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Taipei",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  const parts = Object.fromEntries(fmt.formatToParts(target).map(p => [p.type, p.value]));
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

export function utcIso(hoursAhead) {
  return new Date(Date.now() + hoursAhead * 3600_000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

export function expectedUtcFromTaipei(dueValue) {
  if (typeof dueValue !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(dueValue)) {
    return "";
  }
  const at = Date.parse(`${dueValue}:00+08:00`);
  if (Number.isNaN(at)) return "";
  return new Date(at).toISOString();
}

export function validateDueAtRequest(sentDue, dueValue) {
  const expectedUtc = expectedUtcFromTaipei(dueValue);
  if (!expectedUtc || typeof sentDue !== "string") return false;
  if (!UTC_ISO_RE.test(sentDue) || sentDue.includes("+")) return false;
  return Date.parse(sentDue) === Date.parse(expectedUtc);
}

export function matchesTaipeiDisplay(displayedText, dueValue) {
  const match = typeof dueValue === "string"
    ? /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(dueValue)
    : null;
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour24 = Number(match[4]);
  const minute = match[5];
  if (hour24 > 23 || Number(minute) > 59) return false;
  const h12 = hour24 % 12 === 0 ? 12 : hour24 % 12;
  const periods = hour24 < 12 ? ["凌晨", "清晨", "上午"] : ["中午", "下午", "晚上"];
  const hourPattern = h12 < 10 ? `0?${h12}` : String(h12);
  const re = new RegExp(`${year}年${month}月${day}日\\s*(?:${periods.join("|")})\\s*${hourPattern}:${minute}:00`);
  return re.test(normalizeText(displayedText));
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

async function waitPaint(page) {
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
}

// Scrolls ONCE to `scrollTarget`, measures EVERY target WITHOUT scrolling again,
// asserts every target is fully inside 1440x900, and immediately takes the screenshot.
async function captureFramed(ctx, item, filename, targets, { scrollTarget = null, block = "center" } = {}) {
  assert.match(filename, SAFE_IMAGE_NAME);
  assert.ok(targets.length > 0, `${filename}: requires at least one framing target`);
  for (const t of targets) {
    await t.locator.waitFor({ state: "visible" });
  }
  const anchor = scrollTarget || targets[0].locator;
  await anchor.evaluate((el, blk) => el.scrollIntoView({ block: blk, inline: "nearest" }), block);
  await waitPaint(ctx.page);
  for (const t of targets) {
    const box = await t.locator.boundingBox();
    assert.ok(box, `${item.id} (${filename}): missing bounding box for ${t.label}`);
    assert.ok(
      box.width > 0 && box.height > 0
        && box.x >= -1 && box.y >= -1
        && box.x + box.width <= VIEWPORT.width + 1
        && box.y + box.height <= VIEWPORT.height + 1,
      `${item.id} (${filename}): ${t.label} outside 1440x900 viewport (${JSON.stringify(box)})`,
    );
    item.viewport_checks.push({
      label: t.label,
      screenshot: filename,
      in_viewport: true,
      viewport: { ...VIEWPORT },
      box: {
        x: Math.round(box.x * 100) / 100,
        y: Math.round(box.y * 100) / 100,
        width: Math.round(box.width * 100) / 100,
        height: Math.round(box.height * 100) / 100,
      },
    });
  }
  const fullPath = join(ctx.output, filename);
  const png = await ctx.page.screenshot({ path: fullPath });
  const digest = sha256Hex(png);
  ctx.images[filename] = digest;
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
  let requestBody = null;
  const rawPost = req.postData();
  if (rawPost) {
    try {
      requestBody = JSON.parse(rawPost);
    } catch {
      requestBody = null;
    }
  }
  return {
    method: req.method(),
    path: url.pathname + (url.search || ""),
    status: res.status(),
    if_match: req.headers()["if-match"] ?? null,
    etag: res.headers()["etag"] ?? null,
    requestBody,
    body: await res.json().catch(() => null),
  };
}

async function searchInbox(page, query) {
  const box = page.getByRole("searchbox", { name: "搜尋事件" });
  await box.fill(query);
  return recordBrowserResponse(
    page,
    () => page.getByRole("button", { name: "搜尋" }).click(),
    res => {
      const url = new URL(res.url());
      return url.pathname === CASES_PATH && res.request().method() === "GET"
        && (url.searchParams.get("q") || "") === query.trim();
    },
  );
}

async function refreshInbox(page) {
  return recordBrowserResponse(
    page,
    () => page.getByRole("button", { name: "重新整理" }).click(),
    res => new URL(res.url()).pathname === CASES_PATH && res.request().method() === "GET",
  );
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
    synthetic_source_trigger: null,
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
      const filename = `${id}-failure.png`;
      const png = await ctx.page.screenshot({ path: join(ctx.output, filename) });
      const digest = sha256Hex(png);
      ctx.images[filename] = digest;
      item.screenshots.failure = { file: filename, sha256: digest };
    } catch {
      // Preserve original assertion even if page crashed.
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

async function freshModelEvent(ctx, item, overrides = {}) {
  const event = structuredClone(ctx.modelTemplate);
  event.event_id = randomUUID();
  event.event_version = 1;
  Object.assign(event, overrides);
  const intake = await postDecisionEvent(ctx.origin, ctx.webhook, event);
  recordHttp(item, { method: "POST", path: EVENTS_PATH, status: intake.status, if_match: null, etag: intake.etag });
  assertApi(item, "intake returns 202 accepted", "202/accepted",
    `${intake.status}/${intake.json?.status}`, intake.status === 202 && intake.json?.status === "accepted");
  return { event: intake.payload, caseId: intake.json.decision_case_id };
}

async function openCaseFromInbox(ctx, item, roleKey, eventId, caseId) {
  const initialList = await openInboxClean(ctx.page, ctx.origin, roleKey);
  recordHttp(item, initialList);
  const searchResp = await searchInbox(ctx.page, eventId);
  recordHttp(item, searchResp);
  item.ui_interactions.push(
    { type: "fill", target: "searchbox:搜尋事件" },
    { type: "click", target: "button:搜尋" },
  );
  const row = ctx.page.locator("tbody tr").filter({ hasText: eventId });
  assert.equal(await row.count(), 1, `expected exactly 1 row for ${eventId}`);
  const openResp = await recordBrowserResponse(
    ctx.page,
    () => row.locator("button.decision-event-link").click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}` && res.request().method() === "GET",
  );
  recordHttp(item, openResp);
  item.ui_interactions.push({ type: "click", target: `button.decision-event-link:${eventId}` });
  return openResp;
}

// 1. S05.1.reviewable
async function s05_1_reviewable(ctx, item) {
  const { event, caseId } = await freshModelEvent(ctx, item);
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
  assertDom(item, "queue row shows event_id and version", `${event.event_id} 來源 v1`, rowText,
    rowText.includes(event.event_id) && rowText.includes("來源 v1"));
  assertDom(item, "queue row shows type, symbol, pending state and next step",
    "模型組合 / 增持 2330 / 待接案 / 分析師接手並檢視研究", rowText,
    rowText.includes("模型組合") && rowText.includes("增持 2330")
      && rowText.includes("待接案") && rowText.includes("分析師接手並檢視研究"));
  item.screenshots.before = await captureFramed(ctx, item, "S05.1.reviewable-before.png", [
    { locator: row, label: "S05.1.reviewable queue row" },
  ]);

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
  reloadPromise.catch(() => null);
  const actResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "確認送出" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  item.ui_interactions.push({ type: "click", target: "button:確認送出" });
  recordHttp(item, actResp);
  assertApi(item, "take sent actual If-Match \"1\" and returned 200 ETag \"2\" v2", "If-Match=\"1\" -> 200/\"2\"/v2",
    `If-Match=${actResp.if_match} -> ${actResp.status}/${actResp.etag}/v${actResp.body?.version}`,
    actResp.if_match === '"1"' && actResp.status === 200 && actResp.etag === '"2"' && actResp.body?.version === 2);
  const reloadResp = await reloadPromise;
  recordHttp(item, {
    method: reloadResp.request().method(),
    path: new URL(reloadResp.url()).pathname,
    status: reloadResp.status(),
    if_match: reloadResp.request().headers()["if-match"] ?? null,
    etag: reloadResp.headers()["etag"] ?? null,
  });
  item.original_ids.version = actResp.body.version;

  const statusNotice = ctx.page.locator('section.decision-detail > p[role="status"]').first();
  await statusNotice.waitFor({ state: "visible" });
  const briefEl = ctx.page.locator("dl.decision-brief");
  const formEl = ctx.page.locator("fieldset.decision-command");
  const noticeText = normalizeText(await statusNotice.innerText());
  const briefMap = await readBriefMap(ctx.page);
  const legendText = normalizeText(await formEl.locator("legend").innerText());
  const postOptions = await ctx.page.getByRole("combobox", { name: "選擇操作" })
    .locator("option").evaluateAll(opts => opts.map(o => o.value));

  assertDom(item, "after take status notice visible", "已更新案件，請查看紀錄。", noticeText,
    noticeText.includes("已更新案件，請查看紀錄。"));
  assertDom(item, "after take brief shows 待選研究 and select_research next step", "待選研究 / 比對可用研究，引用或補研",
    JSON.stringify(briefMap),
    briefMap["狀態"] === "待選研究" && briefMap["下一步"] === "比對可用研究，引用或補研");
  assertDom(item, "after take form shows v2 and research handoff option", "案件 v2 操作 + supplement/link_research",
    `${legendText} / ${JSON.stringify(postOptions)}`,
    legendText.includes("案件 v2 操作") && (postOptions.includes("supplement") || postOptions.includes("link_research")));

  item.screenshots.after = await captureFramed(ctx, item, "S05.1.reviewable-after.png", [
    { locator: statusNotice, label: "S05.1.reviewable status notice" },
    { locator: briefEl, label: "S05.1.reviewable brief" },
  ], { scrollTarget: ctx.page.locator("#decision-detail-title"), block: "start" });
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.1.reviewable-form.png", [
    { locator: formEl, label: "S05.1.reviewable v2 action form" },
  ]));
  item.status = "passed";
  ctx.shared.c1 = { event, caseId, version: 2, etag: '"2"' };
}

// 2. S05.1.no_todo
async function s05_1_no_todo(ctx, item) {
  const { event, caseId, version } = ctx.shared.c1;
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, version };

  const initialList = await openInboxClean(ctx.page, ctx.origin, "analyst");
  recordHttp(item, initialList);
  const c1Row = ctx.page.locator("tbody tr").filter({ hasText: event.event_id });
  item.screenshots.before = await captureFramed(ctx, item, "S05.1.no_todo-before.png", [
    { locator: c1Row, label: "S05.1.no_todo initial C1 row" },
  ]);

  const query = "NO-SUCH-DECISION-EVENT-SYN-0000";
  const emptyResp = await searchInbox(ctx.page, query);
  recordHttp(item, emptyResp);
  item.ui_interactions.push(
    { type: "fill", target: "searchbox:搜尋事件" },
    { type: "click", target: "button:搜尋" },
  );
  assertApi(item, "empty search returns 200 with 0 items", "200/items=0",
    `${emptyResp.status}/items=${emptyResp.body?.items?.length}`,
    emptyResp.status === 200 && Array.isArray(emptyResp.body?.items) && emptyResp.body.items.length === 0);

  const emptyPanel = ctx.page.locator('section[data-state="empty"]');
  await emptyPanel.waitFor({ state: "visible" });
  const emptyText = normalizeText(await emptyPanel.innerText());
  const failedCount = await ctx.page.locator('section[data-state="failed"]').count();
  assertDom(item, "empty state shows no todo text and clear button", "目前沒有符合條件的工作 / 無待辦 / 清除篩選",
    emptyText, emptyText.includes("目前沒有符合條件的工作") && emptyText.includes("無待辦") && emptyText.includes("清除篩選"));
  assertDom(item, "no failed error banner during empty state", "0", String(failedCount), failedCount === 0);
  item.screenshots.after = await captureFramed(ctx, item, "S05.1.no_todo-after.png", [
    { locator: emptyPanel, label: "S05.1.no_todo empty state panel" },
  ]);

  const clearedResp = await recordBrowserResponse(
    ctx.page,
    () => emptyPanel.getByRole("button", { name: "清除篩選" }).click(),
    res => {
      const url = new URL(res.url());
      return url.pathname === CASES_PATH && res.request().method() === "GET" && !url.searchParams.get("q");
    },
  );
  recordHttp(item, clearedResp);
  item.ui_interactions.push({ type: "click", target: "button:清除篩選" });
  await c1Row.waitFor({ state: "visible" });
  assertDom(item, "clearing filter restores C1 row", event.event_id, normalizeText(await c1Row.innerText()),
    (await c1Row.count()) === 1);
  item.status = "passed";
}

// 3. S05.1.load_failed
async function s05_1_load_failed(ctx, item) {
  const { event, caseId, version } = ctx.shared.c1;
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, version };

  const initialList = await openInboxClean(ctx.page, ctx.origin, "analyst");
  recordHttp(item, initialList);
  const c1Row = ctx.page.locator("tbody tr").filter({ hasText: event.event_id });
  item.screenshots.before = await captureFramed(ctx, item, "S05.1.load_failed-before.png", [
    { locator: c1Row, label: "S05.1.load_failed initial C1 row" },
  ]);

  let aborted = false;
  const routePattern = `${ctx.origin}${CASES_PATH}**`;
  const abortOnce = async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (!aborted && req.method() === "GET" && url.pathname === CASES_PATH) {
      aborted = true;
      await route.abort("failed");
      return;
    }
    await route.continue();
  };
  await ctx.page.route(routePattern, abortOnce);
  try {
    const failedPanel = ctx.page.locator('section[data-state="failed"]');
    await ctx.page.getByRole("button", { name: "重新整理" }).click();
    item.ui_interactions.push({ type: "click", target: "button:重新整理" });
    await failedPanel.waitFor({ state: "visible" });
    assertApi(item, "list GET was aborted once to simulate intake failure", "aborted=true", String(aborted), aborted);
    const failedText = normalizeText(await failedPanel.innerText());
    const emptyCount = await ctx.page.locator('section[data-state="empty"]').count();
    assertDom(item, "failed state warns it does not mean no todo",
      "決策收件清單載入失敗，不代表沒有待辦 / 此區資料無法取得 / 重新載入 / 舊資料・最後成功載入",
      failedText,
      failedText.includes("決策收件清單載入失敗，不代表沒有待辦")
        && failedText.includes("此區資料無法取得")
        && failedText.includes("重新載入")
        && failedText.includes("舊資料・最後成功載入"));
    assertDom(item, "empty panel not shown on load failure", "0", String(emptyCount), emptyCount === 0);
    item.screenshots.after = await captureFramed(ctx, item, "S05.1.load_failed-after.png", [
      { locator: failedPanel.locator("h3"), label: "S05.1.load_failed error heading" },
      { locator: failedPanel.getByRole("button", { name: "重新載入" }), label: "S05.1.load_failed retry button" },
    ], { scrollTarget: failedPanel.locator("h3"), block: "start" });
  } finally {
    await ctx.page.unroute(routePattern, abortOnce);
  }

  const retryResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.locator('section[data-state="failed"]').getByRole("button", { name: "重新載入" }).click(),
    res => new URL(res.url()).pathname === CASES_PATH && res.request().method() === "GET",
  );
  recordHttp(item, retryResp);
  item.ui_interactions.push({ type: "click", target: "button:重新載入" });
  assertApi(item, "retry GET returns 200", "200", String(retryResp.status), retryResp.status === 200);
  await c1Row.waitFor({ state: "visible" });
  const failedAfter = await ctx.page.locator('section[data-state="failed"]').count();
  assertDom(item, "retry clears failed banner and restores C1", "failed=0, C1 visible",
    `failed=${failedAfter}, C1=${await c1Row.count()}`, failedAfter === 0 && (await c1Row.count()) === 1);
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.1.load_failed-recovered.png", [
    { locator: c1Row, label: "S05.1.load_failed recovered C1 row" },
  ]));
  item.status = "passed";
}

// 4. S05.1.event_updated
async function s05_1_event_updated(ctx, item) {
  const { event, caseId } = ctx.shared.c1;
  const draftReason = "S05.1 保留草稿測試：核對版本差異後再確認（合成）";
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, stale_version: 2, version: 2 };

  const openResp = await openCaseFromInbox(ctx, item, "analyst", event.event_id, caseId);
  assertApi(item, "open C1 returns 200 ETag \"2\"", "200/\"2\"",
    `${openResp.status}/${openResp.etag}`, openResp.status === 200 && openResp.etag === '"2"');

  const actionSelect = ctx.page.getByRole("combobox", { name: "選擇操作" });
  await actionSelect.waitFor({ state: "visible" });
  await actionSelect.selectOption("supplement");
  const reasonBox = ctx.page.getByRole("textbox", { name: "操作原因" });
  await reasonBox.fill(draftReason);
  item.ui_interactions.push(
    { type: "select", target: "combobox:選擇操作=supplement" },
    { type: "fill", target: "textbox:操作原因" },
  );
  item.screenshots.before = await captureFramed(ctx, item, "S05.1.event_updated-before.png", [
    { locator: ctx.page.locator("fieldset.decision-command"), label: "S05.1.event_updated v2 draft form" },
  ]);

  // Official API advances C1 to v3 as research-supervisor while analyst holds v2.
  const supAdvance = await fetchJson(ctx.origin, `${CASES_PATH}/${caseId}/actions`, {
    method: "POST",
    identity: ctx.identities.supervisor,
    headers: {
      "If-Match": '"2"',
      "Idempotency-Key": `ux5-dec-sup:${randomUUID()}`,
    },
    body: {
      action: "set_deadline",
      due_at: utcIso(48),
      reason: "S05.1 併發更新測試：研究主管先核定處理期限（合成）",
    },
  });
  recordHttp(item, {
    method: "POST",
    path: `${CASES_PATH}/${caseId}/actions`,
    status: supAdvance.status,
    if_match: '"2"',
    etag: supAdvance.etag,
  });
  assertApi(item, "supervisor set_deadline advances C1 to v3", "200/\"3\"/v3",
    `${supAdvance.status}/${supAdvance.etag}/v${supAdvance.json?.version}`,
    supAdvance.status === 200 && supAdvance.etag === '"3"' && supAdvance.json?.version === 3);

  const reloadPromise = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}`
      && res.request().method() === "GET"
      && res.headers()["etag"] === '"3"',
  );
  reloadPromise.catch(() => null);
  const staleResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "確認送出" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  item.ui_interactions.push({ type: "click", target: "button:確認送出" });
  recordHttp(item, staleResp);
  assertApi(item, "stale submit sends actual If-Match \"2\" and receives 412 DECISION_VERSION_STALE",
    "If-Match=\"2\" -> 412/DECISION_VERSION_STALE",
    `If-Match=${staleResp.if_match} -> ${staleResp.status}/${staleResp.body?.code}`,
    staleResp.if_match === '"2"' && staleResp.status === 412 && staleResp.body?.code === "DECISION_VERSION_STALE");
  const reloadResp = await reloadPromise;
  recordHttp(item, {
    method: reloadResp.request().method(),
    path: new URL(reloadResp.url()).pathname,
    status: reloadResp.status(),
    if_match: reloadResp.request().headers()["if-match"] ?? null,
    etag: reloadResp.headers()["etag"] ?? null,
  });
  item.original_ids.version = 3;

  const topAlert = ctx.page.locator('section.decision-detail > p[role="alert"]').first();
  const topNotice = ctx.page.locator('section.decision-detail > p[role="status"]').first();
  const formStatus = ctx.page.locator('section.decision-detail form p[role="status"]').first();
  const formEl = ctx.page.locator("fieldset.decision-command");
  await topAlert.waitFor({ state: "visible" });
  await formStatus.waitFor({ state: "visible" });
  const alertText = normalizeText(await topAlert.innerText());
  const topNoticeText = normalizeText(await topNotice.innerText());
  const formStatusText = normalizeText(await formStatus.innerText());
  const legendText = normalizeText(await formEl.locator("legend").innerText());
  const preservedDraft = await ctx.page.getByRole("textbox", { name: "操作原因" }).inputValue();

  assertDom(item, "top alert reports stale version", "案件已更新，請重新載入。", alertText,
    alertText.includes("案件已更新，請重新載入。"));
  assertDom(item, "top notice reports draft kept", "請核對目前版本與操作條件，原草稿已保留。", topNoticeText,
    topNoticeText.includes("請核對目前版本與操作條件，原草稿已保留。"));
  assertDom(item, "form status reports v2 -> v3 update and preserved draft",
    "案件已從 v2 更新到 v3，請核對差異後再送出；原草稿未清除。", formStatusText,
    formStatusText.includes("案件已從 v2 更新到 v3，請核對差異後再送出；原草稿未清除。"));
  assertDom(item, "form reloaded to v3 and textarea kept exact draft", `案件 v3 操作 / ${draftReason}`,
    `${legendText} / ${preservedDraft}`,
    legendText.includes("案件 v3 操作") && preservedDraft === draftReason);

  item.screenshots.after = await captureFramed(ctx, item, "S05.1.event_updated-after.png", [
    { locator: formStatus, label: "S05.1.event_updated form v2->v3 notice" },
    { locator: formEl, label: "S05.1.event_updated v3 form with preserved draft" },
  ], { scrollTarget: formEl, block: "center" });
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.1.event_updated-notice.png", [
    { locator: topNotice, label: "S05.1.event_updated top notice" },
    { locator: topAlert, label: "S05.1.event_updated top 412 alert" },
    { locator: ctx.page.locator("dl.decision-brief"), label: "S05.1.event_updated v3 brief" },
  ], { scrollTarget: ctx.page.locator("#decision-detail-title"), block: "start" }));
  ctx.shared.c1.version = 3;
  ctx.shared.c1.etag = '"3"';
  item.status = "passed";
}

// 5. S05.intake_quarantine_recovery
async function s05_intake_quarantine_recovery(ctx, item) {
  const completeEvent = structuredClone(ctx.modelTemplate);
  completeEvent.event_id = randomUUID();
  completeEvent.event_version = 1;
  const incompleteEvent = structuredClone(completeEvent);
  delete incompleteEvent.rationale;

  const firstResp = await postDecisionEvent(ctx.origin, ctx.webhook, incompleteEvent);
  recordHttp(item, { method: "POST", path: EVENTS_PATH, status: firstResp.status, if_match: null, etag: firstResp.etag });
  assertApi(item, "incomplete first intake returns 422 DECISION_SCHEMA_INVALID", "422/DECISION_SCHEMA_INVALID",
    `${firstResp.status}/${firstResp.json?.code}`,
    firstResp.status === 422 && firstResp.json?.code === "DECISION_SCHEMA_INVALID");
  const badSha = firstResp.payload.payload_sha256;
  item.original_ids = { event_id: completeEvent.event_id, event_version: 1, quarantine_sha256: badSha };

  const initialList = await openInboxClean(ctx.page, ctx.origin, "research-supervisor");
  recordHttp(item, initialList);
  const searchResp = await searchInbox(ctx.page, completeEvent.event_id);
  recordHttp(item, searchResp);
  item.ui_interactions.push(
    { type: "fill", target: "searchbox:搜尋事件" },
    { type: "click", target: "button:搜尋" },
  );
  assertApi(item, "supervisor sees 1 quarantine row", "quarantined=1, rows=1",
    `quarantined=${searchResp.body?.counts?.quarantined}, rows=${searchResp.body?.source_quarantine?.length}`,
    searchResp.body?.counts?.quarantined === 1 && searchResp.body?.source_quarantine?.length === 1);

  const details = ctx.page.locator("details").filter({ hasText: "來源隔離回執（尚未建立案件）" });
  await details.waitFor({ state: "visible" });
  const countsText = normalizeText(await ctx.page.locator("dl.decision-counts").innerText());
  const detailsText = normalizeText(await details.innerText());
  assertDom(item, "quarantine count shows 1", "待查隔離 1", countsText,
    countsText.includes("待查隔離") && countsText.includes("1"));
  assertDom(item, "open quarantine receipt lists missing rationale and pending correction",
    `缺少必填內容 / 缺欄或缺件 / 決策理由 / 待來源更正 / ${completeEvent.event_id} / ${badSha}`,
    detailsText,
    detailsText.includes("缺少必填內容")
      && detailsText.includes("缺欄或缺件")
      && detailsText.includes("決策理由")
      && detailsText.includes("待來源更正")
      && detailsText.includes(completeEvent.event_id)
      && detailsText.includes(badSha));
  item.screenshots.before = await captureFramed(ctx, item, "S05.intake_quarantine_recovery-before.png", [
    { locator: ctx.page.locator("dl.decision-counts"), label: "quarantine count 1" },
    { locator: details, label: "open quarantine receipt" },
  ], { scrollTarget: ctx.page.locator("dl.decision-counts"), block: "start" });

  // Resend complete event with the same event_id and a new Idempotency-Key.
  const secondResp = await postDecisionEvent(ctx.origin, ctx.webhook, completeEvent);
  recordHttp(item, { method: "POST", path: EVENTS_PATH, status: secondResp.status, if_match: null, etag: secondResp.etag });
  assertApi(item, "corrected resend returns 202 accepted", "202/accepted",
    `${secondResp.status}/${secondResp.json?.status}`,
    secondResp.status === 202 && secondResp.json?.status === "accepted");
  const caseId = secondResp.json.decision_case_id;
  item.original_ids.case_id = caseId;
  item.original_ids.version = 1;

  const afterList = await refreshInbox(ctx.page);
  recordHttp(item, afterList);
  item.ui_interactions.push({ type: "click", target: "button:重新整理" });
  assertApi(item, "after correction exactly 1 case and quarantined count 0", "items=1, quarantined=0",
    `items=${afterList.body?.items?.length}, quarantined=${afterList.body?.counts?.quarantined}`,
    afterList.body?.items?.length === 1 && afterList.body?.counts?.quarantined === 0);

  const row = ctx.page.locator("tbody tr").filter({ hasText: completeEvent.event_id });
  await row.waitFor({ state: "visible" });
  assertDom(item, "table has exactly 1 case row for corrected event", "1 row / 待接案",
    `count=${await row.count()}, text=${normalizeText(await row.innerText())}`,
    (await row.count()) === 1 && normalizeText(await row.innerText()).includes("待接案"));
  const countsAfter = normalizeText(await ctx.page.locator("dl.decision-counts").innerText());
  assertDom(item, "quarantine counter cleared after recovery", "no 待查隔離", countsAfter,
    !countsAfter.includes("待查隔離"));

  // Resolved <details> collapses automatically in DecisionInbox.tsx; click summary to expand it.
  const summary = details.locator("summary");
  await summary.click();
  item.ui_interactions.push({ type: "click", target: "summary:來源隔離回執（尚未建立案件）" });
  const resolvedText = normalizeText(await details.innerText());
  assertDom(item, "resolved quarantine row marked 已更正並建立案件 with old sha256",
    `已更正並建立案件 / ${badSha}`, resolvedText,
    resolvedText.includes("已更正並建立案件") && resolvedText.includes(badSha));
  item.screenshots.after = await captureFramed(ctx, item, "S05.intake_quarantine_recovery-after.png", [
    { locator: row, label: "single created case row" },
    { locator: details, label: "expanded resolved quarantine receipt" },
  ], { scrollTarget: ctx.page.locator("dl.decision-counts"), block: "start" });
  item.status = "passed";
}

// 6. S05.quarantine_rbac
async function s05_quarantine_rbac(ctx, item) {
  const incompleteEvent = structuredClone(ctx.modelTemplate);
  incompleteEvent.event_id = randomUUID();
  incompleteEvent.event_version = 1;
  delete incompleteEvent.rationale;
  const intake = await postDecisionEvent(ctx.origin, ctx.webhook, incompleteEvent);
  recordHttp(item, { method: "POST", path: EVENTS_PATH, status: intake.status, if_match: null, etag: intake.etag });
  assertApi(item, "incomplete event for RBAC returns 422", "422/DECISION_SCHEMA_INVALID",
    `${intake.status}/${intake.json?.code}`,
    intake.status === 422 && intake.json?.code === "DECISION_SCHEMA_INVALID");
  const badSha = intake.payload.payload_sha256;
  item.original_ids = { event_id: incompleteEvent.event_id, event_version: 1, quarantine_sha256: badSha };

  const analystInit = await openInboxClean(ctx.page, ctx.origin, "analyst");
  recordHttp(item, analystInit);
  const analystSearch = await searchInbox(ctx.page, incompleteEvent.event_id);
  recordHttp(item, analystSearch);
  item.ui_interactions.push(
    { type: "fill", target: "searchbox:搜尋事件" },
    { type: "click", target: "button:搜尋" },
  );
  assertApi(item, "analyst GET returns empty source_quarantine", "source_quarantine=0, quarantined=0",
    `rows=${analystSearch.body?.source_quarantine?.length}, q=${analystSearch.body?.counts?.quarantined}`,
    analystSearch.body?.source_quarantine?.length === 0 && analystSearch.body?.counts?.quarantined === 0);

  const analystDetailsCount = await ctx.page.locator("summary").filter({ hasText: "來源隔離回執" }).count();
  const analystCountsText = normalizeText(await ctx.page.locator("dl.decision-counts").innerText());
  assertDom(item, "analyst does not see quarantine section or counter", "details=0, no 待查隔離",
    `details=${analystDetailsCount}, counts=${analystCountsText}`,
    analystDetailsCount === 0 && !analystCountsText.includes("待查隔離"));
  item.screenshots.before = await captureFramed(ctx, item, "S05.quarantine_rbac-before.png", [
    { locator: ctx.page.locator("dl.decision-counts"), label: "analyst counts without quarantine" },
    { locator: ctx.page.locator('section[data-state="empty"]'), label: "analyst empty view without quarantine" },
  ], { scrollTarget: ctx.page.locator("dl.decision-counts"), block: "start" });

  // Switch identity on the same page to research-supervisor.
  const supInit = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.locator(".identity select").selectOption("research-supervisor"),
    res => new URL(res.url()).pathname === CASES_PATH && res.request().method() === "GET",
  );
  recordHttp(item, supInit);
  item.ui_interactions.push({ type: "select", target: "select:.identity=research-supervisor" });
  const supSearch = await searchInbox(ctx.page, incompleteEvent.event_id);
  recordHttp(item, supSearch);
  item.ui_interactions.push(
    { type: "fill", target: "searchbox:搜尋事件" },
    { type: "click", target: "button:搜尋" },
  );
  assertApi(item, "research-supervisor GET returns 1 quarantine row", "rows=1, quarantined=1",
    `rows=${supSearch.body?.source_quarantine?.length}, q=${supSearch.body?.counts?.quarantined}`,
    supSearch.body?.source_quarantine?.length === 1 && supSearch.body?.counts?.quarantined === 1);

  const details = ctx.page.locator("details").filter({ hasText: "來源隔離回執（尚未建立案件）" });
  await details.waitFor({ state: "visible" });
  const supCountsText = normalizeText(await ctx.page.locator("dl.decision-counts").innerText());
  const detailsText = normalizeText(await details.innerText());
  assertDom(item, "research-supervisor sees quarantine section and counter",
    `待查隔離 1 / 缺少必填內容 / 決策理由 / 待來源更正 / ${incompleteEvent.event_id}`,
    `${supCountsText} | ${detailsText}`,
    supCountsText.includes("待查隔離")
      && supCountsText.includes("1")
      && detailsText.includes("缺少必填內容")
      && detailsText.includes("決策理由")
      && detailsText.includes("待來源更正")
      && detailsText.includes(incompleteEvent.event_id));
  item.screenshots.after = await captureFramed(ctx, item, "S05.quarantine_rbac-after.png", [
    { locator: ctx.page.locator("dl.decision-counts"), label: "supervisor counts with quarantine 1" },
    { locator: details, label: "supervisor visible quarantine receipt" },
  ], { scrollTarget: ctx.page.locator("dl.decision-counts"), block: "start" });
  item.status = "passed";
}

// 7. S05.1.source_conflict
async function s05_1_source_conflict(ctx, item) {
  const { event, caseId } = await freshModelEvent(ctx, item);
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
  assertDom(item, "initial row is 待接案 before conflict", "待接案", normalizeText(await row.innerText()),
    normalizeText(await row.innerText()).includes("待接案"));
  item.screenshots.before = await captureFramed(ctx, item, "S05.1.source_conflict-before.png", [
    { locator: row, label: "S05.1.source_conflict row before conflict" },
  ]);

  const conflictEvent = {
    ...structuredClone(event),
    event_version: 2,
    rationale: "S05.1 同編號異內容衝突版本（合成）",
  };
  const conflictResp = await postDecisionEvent(ctx.origin, ctx.webhook, conflictEvent);
  recordHttp(item, { method: "POST", path: EVENTS_PATH, status: conflictResp.status, if_match: null, etag: conflictResp.etag });
  assertApi(item, "conflicting resend returns 409 DECISION_HASH_CONFLICT", "409/DECISION_HASH_CONFLICT",
    `${conflictResp.status}/${conflictResp.json?.code}`,
    conflictResp.status === 409 && conflictResp.json?.code === "DECISION_HASH_CONFLICT");
  const conflictSha = conflictResp.payload.payload_sha256;

  const afterList = await refreshInbox(ctx.page);
  recordHttp(item, afterList);
  item.ui_interactions.push({ type: "click", target: "button:重新整理" });
  const rowAfterText = normalizeText(await row.innerText());
  const countsAfter = normalizeText(await ctx.page.locator("dl.decision-counts").innerText());
  assertDom(item, "queue row shows 來源衝突 and 研究主管處置來源衝突", "來源衝突 / 研究主管處置來源衝突 / 待查隔離 1",
    `${countsAfter} | ${rowAfterText}`,
    rowAfterText.includes("來源衝突") && rowAfterText.includes("研究主管處置來源衝突")
      && countsAfter.includes("待查隔離") && countsAfter.includes("1"));
  item.screenshots.after = await captureFramed(ctx, item, "S05.1.source_conflict-after.png", [
    { locator: ctx.page.locator("dl.decision-counts"), label: "S05.1.source_conflict quarantined count 1" },
    { locator: row, label: "S05.1.source_conflict queue row" },
  ], { scrollTarget: ctx.page.locator("dl.decision-counts"), block: "start" });

  const detailResp = await recordBrowserResponse(
    ctx.page,
    () => row.locator("button.decision-event-link").click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}` && res.request().method() === "GET",
  );
  recordHttp(item, detailResp);
  item.ui_interactions.push({ type: "click", target: `button.decision-event-link:${event.event_id}` });
  assertApi(item, "detail after conflict returns 200 ETag \"2\"", "200/\"2\"",
    `${detailResp.status}/${detailResp.etag}`, detailResp.status === 200 && detailResp.etag === '"2"');
  item.original_ids.version = 2;
  item.original_ids.conflict_sha256 = conflictSha;

  const briefMap = await readBriefMap(ctx.page);
  const anomalySection = ctx.page.locator('section[aria-label="異常分類"]');
  const versionHistory = ctx.page.locator("details").filter({ hasText: "原事件與重送版本對照（唯讀原始）" });
  const unavailableEl = ctx.page.locator("p.decision-unavailable");
  assertDom(item, "detail brief shows 來源衝突", "來源衝突", JSON.stringify(briefMap), briefMap["狀態"] === "來源衝突");
  assertDom(item, "anomaly section shows 同編號異內容", "同編號異內容", normalizeText(await anomalySection.innerText()),
    normalizeText(await anomalySection.innerText()).includes("同編號異內容"));
  assertDom(item, "version history lists 重送版本 v2", "重送版本 v2", normalizeText(await versionHistory.innerText()),
    normalizeText(await versionHistory.innerText()).includes("重送版本 v2"));
  assertDom(item, "analyst cannot sign or deliver while conflicted", "來源衝突待研究主管處置，處置前不可簽署或交付。",
    normalizeText(await unavailableEl.innerText()),
    normalizeText(await unavailableEl.innerText()).includes("來源衝突待研究主管處置，處置前不可簽署或交付。"));

  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.1.source_conflict-detail.png", [
    { locator: ctx.page.locator("dl.decision-brief"), label: "conflict detail brief" },
    { locator: anomalySection, label: "conflict anomaly class" },
  ], { scrollTarget: ctx.page.locator("#decision-detail-title"), block: "start" }));
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.1.source_conflict-unavailable.png", [
    { locator: versionHistory, label: "conflict version history v2" },
    { locator: unavailableEl, label: "conflict unavailable message" },
  ], { scrollTarget: versionHistory, block: "start" }));

  ctx.shared.c4 = { event, caseId, conflictEvent, conflictSha, version: 2, etag: '"2"' };
  item.status = "passed";
}

// 8. S05.2.source_not_found
async function s05_2_source_not_found(ctx, item) {
  const { event, caseId, conflictSha } = ctx.shared.c4;
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, version: 2, conflict_sha256: conflictSha };

  const openResp = await openCaseFromInbox(ctx, item, "research-supervisor", event.event_id, caseId);
  assertApi(item, "supervisor opens C4 returns 200 ETag \"2\"", "200/\"2\"",
    `${openResp.status}/${openResp.etag}`, openResp.status === 200 && openResp.etag === '"2"');

  const versionHistory = ctx.page.locator("details").filter({ hasText: "原事件與重送版本對照（唯讀原始）" });
  await versionHistory.waitFor({ state: "visible" });
  item.screenshots.before = await captureFramed(ctx, item, "S05.2.source_not_found-before.png", [
    { locator: versionHistory, label: "version history before query_source" },
  ]);

  const reloadPromise = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}`
      && res.request().method() === "GET"
      && res.headers()["etag"] === '"3"',
  );
  reloadPromise.catch(() => null);
  const queryResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "查詢原事件" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  item.ui_interactions.push({ type: "click", target: "button:查詢原事件" });
  recordHttp(item, queryResp);
  assertApi(item, "query_source sends actual If-Match \"2\" and returns 200 ETag \"3\" v3",
    "If-Match=\"2\" -> 200/\"3\"/v3",
    `If-Match=${queryResp.if_match} -> ${queryResp.status}/${queryResp.etag}/v${queryResp.body?.version}`,
    queryResp.if_match === '"2"' && queryResp.status === 200 && queryResp.etag === '"3"' && queryResp.body?.version === 3);
  const reloadResp = await reloadPromise;
  recordHttp(item, {
    method: reloadResp.request().method(),
    path: new URL(reloadResp.url()).pathname,
    status: reloadResp.status(),
    if_match: reloadResp.request().headers()["if-match"] ?? null,
    etag: reloadResp.headers()["etag"] ?? null,
  });
  item.original_ids.version = 3;

  const statusNotice = ctx.page.locator('section.decision-detail > p[role="status"]').first();
  await statusNotice.waitFor({ state: "visible" });
  const noticeText = normalizeText(await statusNotice.innerText());
  const historyText = normalizeText(await versionHistory.innerText());
  const actionSelect = ctx.page.getByRole("combobox", { name: "選擇操作" });
  const optionValues = await actionSelect.locator("option").evaluateAll(opts => opts.map(o => o.value));

  assertDom(item, "query_source notice displayed", "原事件查詢已記錄，請看下方核驗結果。", noticeText,
    noticeText.includes("原事件查詢已記錄，請看下方核驗結果。"));
  assertDom(item, "version history shows not_found and guidance",
    "原事件查無 / DECISION_SOURCE_NOT_FOUND / 來源已明確回覆查無此版本。請查傳輸與來源，不可自行建立來源事件。",
    historyText,
    historyText.includes("原事件查無")
      && historyText.includes("DECISION_SOURCE_NOT_FOUND")
      && historyText.includes("來源已明確回覆查無此版本。請查傳輸與來源，不可自行建立來源事件。"));
  assertDom(item, "adopt_version is NOT offered when source answers not_found", "no adopt_version",
    JSON.stringify(optionValues), !optionValues.includes("adopt_version"));

  item.screenshots.after = await captureFramed(ctx, item, "S05.2.source_not_found-after.png", [
    { locator: versionHistory, label: "version history showing DECISION_SOURCE_NOT_FOUND" },
  ]);
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.2.source_not_found-notice.png", [
    { locator: statusNotice, label: "query_source status notice" },
    { locator: ctx.page.locator("dl.decision-brief"), label: "C4 v3 brief" },
  ], { scrollTarget: ctx.page.locator("#decision-detail-title"), block: "start" }));
  ctx.shared.c4.version = 3;
  ctx.shared.c4.etag = '"3"';
  item.status = "passed";
}

// 9. S05.2.conflict_resolved
async function s05_2_conflict_resolved(ctx, item) {
  const { event, caseId, conflictSha } = ctx.shared.c4;
  const resolveReason = "S05.2 衝突解決：原事件查無新版，維持原版 v1（合成）";
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, version: 3, conflict_sha256: conflictSha };

  const openResp = await openCaseFromInbox(ctx, item, "research-supervisor", event.event_id, caseId);
  assertApi(item, "supervisor opens C4 v3 returns 200 ETag \"3\"", "200/\"3\"",
    `${openResp.status}/${openResp.etag}`, openResp.status === 200 && openResp.etag === '"3"');

  const versionHistory = ctx.page.locator("details").filter({ hasText: "原事件與重送版本對照（唯讀原始）" });
  assertDom(item, "conflict unresolved before retain_original", "尚未處置", normalizeText(await versionHistory.innerText()),
    normalizeText(await versionHistory.innerText()).includes("尚未處置"));
  item.screenshots.before = await captureFramed(ctx, item, "S05.2.conflict_resolved-before.png", [
    { locator: versionHistory, label: "version history before retain_original" },
  ]);

  await ctx.page.getByRole("combobox", { name: "選擇操作" }).selectOption("retain_original");
  await ctx.page.getByRole("textbox", { name: "操作原因" }).fill(resolveReason);
  item.ui_interactions.push(
    { type: "select", target: "combobox:選擇操作=retain_original" },
    { type: "fill", target: "textbox:操作原因" },
  );

  const reloadPromise = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}`
      && res.request().method() === "GET"
      && res.headers()["etag"] === '"4"',
  );
  reloadPromise.catch(() => null);
  const actResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "確認送出" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  item.ui_interactions.push({ type: "click", target: "button:確認送出" });
  recordHttp(item, actResp);
  assertApi(item, "retain_original sends actual If-Match \"3\" and returns 200 ETag \"4\" v4 conflict_pending=false",
    "If-Match=\"3\" -> 200/\"4\"/v4/conflict_pending=false",
    `If-Match=${actResp.if_match} -> ${actResp.status}/${actResp.etag}/v${actResp.body?.version}/conflict_pending=${actResp.body?.conflict_pending}`,
    actResp.if_match === '"3"' && actResp.status === 200 && actResp.etag === '"4"'
      && actResp.body?.version === 4 && actResp.body?.conflict_pending === false);
  const reloadResp = await reloadPromise;
  recordHttp(item, {
    method: reloadResp.request().method(),
    path: new URL(reloadResp.url()).pathname,
    status: reloadResp.status(),
    if_match: reloadResp.request().headers()["if-match"] ?? null,
    etag: reloadResp.headers()["etag"] ?? null,
  });
  item.original_ids.version = 4;

  const supActorId = ctx.identities.supervisor.actor_id;
  const briefMap = await readBriefMap(ctx.page);
  const historyText = normalizeText(await versionHistory.innerText());
  const row = ctx.page.locator("tbody tr").filter({ hasText: event.event_id });
  const rowText = normalizeText(await row.innerText());

  assertDom(item, "brief returned to 待接案 and take next step", "待接案 / 分析師接手並檢視研究",
    JSON.stringify(briefMap),
    briefMap["狀態"] === "待接案" && briefMap["下一步"] === "分析師接手並檢視研究");
  assertDom(item, "version history records adopted version, decider actor ID and reason",
    `目前採用 v1 / 維持原版 v1 / 決定人 ${supActorId} / ${resolveReason}`,
    historyText,
    historyText.includes("目前採用 v1")
      && historyText.includes("維持原版 v1")
      && historyText.includes(`決定人 ${supActorId}`)
      && historyText.includes(resolveReason));
  assertDom(item, "queue row returned to 待接案", "待接案", rowText, rowText.includes("待接案"));

  item.screenshots.after = await captureFramed(ctx, item, "S05.2.conflict_resolved-after.png", [
    { locator: versionHistory, label: "version history showing resolution" },
  ]);
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.2.conflict_resolved-brief.png", [
    { locator: ctx.page.locator("dl.decision-brief"), label: "resolved brief" },
  ], { scrollTarget: ctx.page.locator("#decision-detail-title"), block: "start" }));
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.2.conflict_resolved-queue.png", [
    { locator: row, label: "queue row returned to 待接案" },
  ]));
  item.status = "passed";
}

// 10. S05.2.awaiting_source
async function s05_2_awaiting_source(ctx, item) {
  const { event, caseId } = await freshModelEvent(ctx, item);
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, version: 1 };

  const openResp = await openCaseFromInbox(ctx, item, "analyst", event.event_id, caseId);
  assertApi(item, "open C5 returns 200 ETag \"1\"", "200/\"1\"",
    `${openResp.status}/${openResp.etag}`, openResp.status === 200 && openResp.etag === '"1"');

  // Take C5 first so request_evidence is available.
  await ctx.page.getByRole("combobox", { name: "選擇操作" }).selectOption("take");
  await ctx.page.getByRole("textbox", { name: "操作原因" }).fill("S05.2 接手後檢查風險假設缺項（合成）");
  const takeReload = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}`
      && res.request().method() === "GET"
      && res.headers()["etag"] === '"2"',
  );
  takeReload.catch(() => null);
  const takeResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "確認送出" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  recordHttp(item, takeResp);
  item.ui_interactions.push(
    { type: "select", target: "combobox:選擇操作=take" },
    { type: "fill", target: "textbox:操作原因" },
    { type: "click", target: "button:確認送出" },
  );
  assertApi(item, "take C5 sends actual If-Match \"1\" and returns 200 ETag \"2\"", "If-Match=\"1\" -> 200/\"2\"",
    `If-Match=${takeResp.if_match} -> ${takeResp.status}/${takeResp.etag}`,
    takeResp.if_match === '"1"' && takeResp.status === 200 && takeResp.etag === '"2"');
  await takeReload;
  item.original_ids.version = 2;

  const formEl = ctx.page.locator("fieldset.decision-command");
  await formEl.waitFor({ state: "visible" });
  item.screenshots.before = await captureFramed(ctx, item, "S05.2.awaiting_source-before.png", [
    { locator: formEl, label: "C5 v2 action form before request_evidence" },
  ]);

  const dueValue = taipeiParts(24);
  await ctx.page.getByRole("combobox", { name: "選擇操作" }).selectOption("request_evidence");
  const itemSet = ctx.page.locator("fieldset.decision-item").first();
  await itemSet.getByRole("combobox", { name: "缺少的欄位" }).selectOption("risks");
  await itemSet.getByRole("textbox", { name: "資料期" }).fill("2026-12");
  await itemSet.getByRole("textbox", { name: "引用" }).fill("EVD-SYN-S05-2");
  await itemSet.getByRole("textbox", { name: "補充說明" }).fill("請補充模型風險假設原始依據（合成）");
  await ctx.page.getByLabel("要求回覆時間（台北時間）").fill(dueValue);
  await ctx.page.getByRole("textbox", { name: "操作原因" }).fill("S05.2 待來源補齊：缺風險說明依據（合成）");
  item.ui_interactions.push(
    { type: "select", target: "combobox:選擇操作=request_evidence" },
    { type: "select", target: "combobox:缺少的欄位=risks" },
    { type: "fill", target: "textbox:資料期" },
    { type: "fill", target: "textbox:引用" },
    { type: "fill", target: "textbox:補充說明" },
    { type: "fill", target: "input:要求回覆時間（台北時間）" },
    { type: "fill", target: "textbox:操作原因" },
  );

  const reqReload = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}`
      && res.request().method() === "GET"
      && res.headers()["etag"] === '"3"',
  );
  reqReload.catch(() => null);
  const reqResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "確認送出" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  item.ui_interactions.push({ type: "click", target: "button:確認送出" });
  recordHttp(item, reqResp);
  if (reqResp.status !== 200) {
    const topAlert = ctx.page.locator('section.decision-detail > p[role="alert"]').first();
    let alertText = "";
    try {
      await topAlert.waitFor({ state: "visible", timeout: 5000 });
      alertText = normalizeText(await topAlert.innerText());
      await ctx.page.locator("#decision-detail-title").evaluate(
        el => el.scrollIntoView({ block: "start", inline: "nearest" }),
      );
      await waitPaint(ctx.page);
    } catch {
      // Preserve actual HTTP response failure even if no alert rendered.
    }
    const sentDue = reqResp.requestBody?.due_at ?? null;
    const code = reqResp.body?.code ?? "unknown";
    const detail = reqResp.body?.detail ?? "";
    const actualSummary = `If-Match=${reqResp.if_match} -> ${reqResp.status}/${code} (${detail}); sent_due_at=${sentDue}; ui_alert=${alertText}`;
    item.assertions.push({
      source: "api",
      description: "request_evidence sends actual If-Match \"2\" and returns 200 ETag \"3\" needs_evidence",
      expected: 'If-Match="2" -> 200/"3"/needs_evidence',
      actual: actualSummary,
      passed: false,
    });
    if (alertText) {
      item.assertions.push({
        source: "dom",
        description: "request_evidence UI submission should not render error alert",
        expected: "no error alert",
        actual: alertText,
        passed: false,
      });
    }
    const err = new Error(
      `${item.id}: request_evidence UI submit rejected (${actualSummary})`,
    );
    err.defectClassification = "product";
    throw err;
  }
  assertApi(item, "request_evidence sends actual If-Match \"2\" and returns 200 ETag \"3\" needs_evidence",
    "If-Match=\"2\" -> 200/\"3\"/needs_evidence",
    `If-Match=${reqResp.if_match} -> ${reqResp.status}/${reqResp.etag}/${reqResp.body?.state}`,
    reqResp.if_match === '"2"' && reqResp.status === 200 && reqResp.etag === '"3"' && reqResp.body?.state === "needs_evidence");
  const expectedDueUtc = expectedUtcFromTaipei(dueValue);
  const sentDue = reqResp.requestBody?.due_at ?? null;
  assertApi(item, "request_evidence sends UTC Z due_at matching Taipei input",
    expectedDueUtc,
    String(sentDue),
    validateDueAtRequest(sentDue, dueValue));
  const respDue = reqResp.body?.evidence_requests?.at(-1)?.due_at ?? null;
  assertApi(item, "request_evidence response records matching UTC due_at",
    expectedDueUtc,
    String(respDue),
    typeof respDue === "string" && UTC_ISO_RE.test(respDue) && Date.parse(respDue) === Date.parse(expectedDueUtc));
  const reqReloadResp = await reqReload;
  recordHttp(item, {
    method: reqReloadResp.request().method(),
    path: new URL(reqReloadResp.url()).pathname,
    status: reqReloadResp.status(),
    if_match: reqReloadResp.request().headers()["if-match"] ?? null,
    etag: reqReloadResp.headers()["etag"] ?? null,
  });
  item.original_ids.version = 3;

  const returnedPanel = ctx.page.locator('section.decision-detail section[data-state="returned"]');
  await returnedPanel.waitFor({ state: "visible" });
  const briefMap = await readBriefMap(ctx.page);
  const returnedText = normalizeText(await returnedPanel.innerText());
  const reqDetails = ctx.page.locator("details").filter({ hasText: "補充要求（1 次）" });
  const reqDetailsText = normalizeText(await reqDetails.innerText());
  const optionsAfter = await ctx.page.getByRole("combobox", { name: "選擇操作" })
    .locator("option").evaluateAll(opts => opts.map(o => o.value));
  const expectedTaipeiText = normalizeText(await ctx.page.evaluate(
    iso => new Intl.DateTimeFormat("zh-TW", {
      timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "medium",
    }).format(new Date(iso)),
    expectedDueUtc,
  ));

  assertDom(item, "brief shows 待補證據 and 等待來源補齊", "待補證據 / 等待來源補齊",
    JSON.stringify(briefMap), briefMap["狀態"] === "待補證據" && briefMap["下一步"] === "等待來源補齊");
  assertDom(item, "returned panel shows missing item, no manual fill rule, and due time",
    "退回補正 / 風險說明 / 由來源重新提供附件或送出新版，平台不代填原始內容 / 要求回覆時間",
    returnedText,
    returnedText.includes("退回補正")
      && returnedText.includes("風險說明")
      && returnedText.includes("由來源重新提供附件或送出新版，平台不代填原始內容")
      && returnedText.includes("要求回覆時間")
      && !returnedText.includes("要求回覆時間 未提供"));
  assertDom(item, "returned panel shows exact Taipei due time",
    `要求回覆時間 ${expectedTaipeiText}`,
    returnedText,
    matchesTaipeiDisplay(expectedTaipeiText, dueValue) && returnedText.includes(`要求回覆時間 ${expectedTaipeiText}`));
  assertDom(item, "open evidence request section shows recorded fields", "補充要求（1 次） / 2026-12 / EVD-SYN-S05-2",
    reqDetailsText, reqDetailsText.includes("補充要求（1 次）") && reqDetailsText.includes("2026-12") && reqDetailsText.includes("EVD-SYN-S05-2"));
  assertDom(item, "evidence request details shows exact Taipei due time",
    `要求回覆 ${expectedTaipeiText}`,
    reqDetailsText,
    matchesTaipeiDisplay(expectedTaipeiText, dueValue) && reqDetailsText.includes(`要求回覆 ${expectedTaipeiText}`));
  assertDom(item, "supplement and link_research unavailable while awaiting source", "no supplement/link_research",
    JSON.stringify(optionsAfter), !optionsAfter.includes("supplement") && !optionsAfter.includes("link_research"));

  item.screenshots.after = await captureFramed(ctx, item, "S05.2.awaiting_source-after.png", [
    { locator: ctx.page.locator("dl.decision-brief"), label: "awaiting_source brief" },
    { locator: returnedPanel, label: "awaiting_source returned StatePanel" },
  ], { scrollTarget: ctx.page.locator("#decision-detail-title"), block: "start" });
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.2.awaiting_source-requests.png", [
    { locator: reqDetails, label: "open 補充要求（1 次）" },
  ]));
  item.status = "passed";
}

async function triggerSyntheticSourceWithdrawal(ctx, event, sourceVersion = 2) {
  assert.ok(ctx.sourceNoticeTriggerFile && ctx.sourceNoticeAckFile, "missing _serve source notice control files");
  try {
    unlinkSync(ctx.sourceNoticeAckFile);
  } catch (err) {
    if (err?.code !== "ENOENT") throw err;
  }
  const reqPayload = {
    tenant_id: EXPECTED_TENANT_ID,
    portfolio: event.portfolio,
    event_id: event.event_id,
    event_version: event.event_version,
    state: "withdrawn",
    source_version: sourceVersion,
  };
  writeJsonAtomic(ctx.sourceNoticeTriggerFile, reqPayload);
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    let raw = null;
    try {
      raw = readFileSync(ctx.sourceNoticeAckFile, "utf8");
    } catch (err) {
      if (err?.code === "ENOENT" || err?.code === "EPERM" || err?.code === "EBUSY" || err?.code === "EACCES") {
        await delay(50);
        continue;
      }
      throw err;
    }
    let ack;
    try {
      ack = JSON.parse(raw);
    } catch {
      await delay(50);
      continue;
    }
    assert.equal(ack.ok, true, `synthetic source withdrawal rejected: ${ack.error || "unknown"}`);
    assert.equal(ack.event_id, event.event_id, "synthetic source withdrawal ack event_id mismatch");
    assert.equal(ack.state, "withdrawn", "synthetic source withdrawal ack state mismatch");
    return ack;
  }
  throw new Error(`timed out waiting for _serve withdrawn SourceCondition ack for ${event.event_id}`);
}

// 11. S05.2.source_withdrawn (MUST remain last)
async function s05_2_source_withdrawn(ctx, item) {
  const { event, caseId } = await freshModelEvent(ctx, item);
  item.original_ids = { event_id: event.event_id, case_id: caseId, event_version: 1, version: 1 };

  const openResp = await openCaseFromInbox(ctx, item, "research-supervisor", event.event_id, caseId);
  assertApi(item, "supervisor opens C6 returns 200 ETag \"1\"", "200/\"1\"",
    `${openResp.status}/${openResp.etag}`, openResp.status === 200 && openResp.etag === '"1"');

  const sourcePanel = ctx.page.locator('section[aria-label="來源現況與對客影響"]');
  await sourcePanel.waitFor({ state: "visible" });
  const statusResp = await recordBrowserResponse(
    ctx.page,
    () => sourcePanel.getByRole("button", { name: "查詢來源現況" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/source-status` && res.request().method() === "GET",
  );
  recordHttp(item, statusResp);
  item.ui_interactions.push({ type: "click", target: "button:查詢來源現況" });

  await sourcePanel.getByText("來源有效").waitFor({ state: "visible" });
  const sourceText = normalizeText(await sourcePanel.innerText());
  const optionLabels = await ctx.page.getByRole("combobox", { name: "選擇操作" })
    .locator("option").evaluateAll(opts => opts.map(o => o.textContent.trim()));
  assertDom(item, "screen shows 來源有效 with no withdrawal trigger", "來源有效, no 撤銷 action",
    `${sourceText} | ${JSON.stringify(optionLabels)}`,
    sourceText.includes("來源有效") && optionLabels.includes("接手並檢視研究")
      && optionLabels.includes("不採用並結案")
      && !optionLabels.some(l => l.includes("撤銷")));

  item.screenshots.before = await captureFramed(ctx, item, "S05.2.source_withdrawn-before.png", [
    { locator: sourcePanel, label: "C6 source status panel showing 來源有效" },
    { locator: ctx.page.locator("fieldset.decision-command"), label: "C6 action form before synthetic withdrawal" },
  ], { scrollTarget: sourcePanel, block: "start" });

  // Inject withdrawn SourceCondition in the tool's own _serve process only.
  const ack = await triggerSyntheticSourceWithdrawal(ctx, event, 2);
  item.synthetic_source_trigger = {
    mechanism: WITHDRAWAL_TRIGGER_MECHANISM,
    state: "withdrawn",
    event_id: event.event_id,
    event_version: event.event_version,
    source_version: ack.source_version,
    source_time: ack.source_time,
    closure_operation: "POST /api/v1/decision-cases/{id}/actions (action=take -> 409 DECISION_SOURCE_WITHDRAWN)",
    note: "合成來源觸發：僅於工具 _serve 程序對 SyntheticSourceAuthority.conditions 寫入 withdrawn SourceCondition，再於正式畫面送出「接手並檢視研究」取得 409 DECISION_SOURCE_WITHDRAWN 觸發正式結案；未改寫案件、資料庫、權限或受測版檔案，亦未以人工「不採用並結案」代替。",
  };

  // Trigger formal closure via UI take -> 409 DECISION_SOURCE_WITHDRAWN (NEVER manual decline).
  await ctx.page.getByRole("combobox", { name: "選擇操作" }).selectOption("take");
  await ctx.page.getByRole("textbox", { name: "操作原因" }).fill("S05.2 來源撤銷驗證：對原案送出接手以觸發來源核驗（合成）");
  item.ui_interactions.push(
    { type: "select", target: "combobox:選擇操作=take" },
    { type: "fill", target: "textbox:操作原因" },
  );

  const reloadPromise = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}`
      && res.request().method() === "GET"
      && res.headers()["etag"] === '"2"',
  );
  reloadPromise.catch(() => null);
  const statusAfterPromise = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/source-status`
      && res.request().method() === "GET"
      && res.status() === 200,
  );
  statusAfterPromise.catch(() => null);
  const listReloadPromise = ctx.page.waitForResponse(
    res => new URL(res.url()).pathname === CASES_PATH
      && res.request().method() === "GET"
      && res.status() === 200,
  );
  listReloadPromise.catch(() => null);

  const takeResp = await recordBrowserResponse(
    ctx.page,
    () => ctx.page.getByRole("button", { name: "確認送出" }).click(),
    res => new URL(res.url()).pathname === `${CASES_PATH}/${caseId}/actions` && res.request().method() === "POST",
  );
  item.ui_interactions.push({ type: "click", target: "button:確認送出" });
  recordHttp(item, takeResp);
  assertApi(item, "take after synthetic withdrawal sends actual If-Match \"1\" and returns 409 DECISION_SOURCE_WITHDRAWN",
    'If-Match="1" -> 409/DECISION_SOURCE_WITHDRAWN',
    `If-Match=${takeResp.if_match} -> ${takeResp.status}/${takeResp.body?.code}`,
    takeResp.if_match === '"1"' && takeResp.status === 409 && takeResp.body?.code === "DECISION_SOURCE_WITHDRAWN");

  const reloadResp = await reloadPromise;
  recordHttp(item, {
    method: reloadResp.request().method(),
    path: new URL(reloadResp.url()).pathname,
    status: reloadResp.status(),
    if_match: reloadResp.request().headers()["if-match"] ?? null,
    etag: reloadResp.headers()["etag"] ?? null,
  });
  assertApi(item, "reloaded C6 after withdrawal returns 200 ETag \"2\"", '200/"2"',
    `${reloadResp.status()}/${reloadResp.headers()["etag"] ?? null}`,
    reloadResp.status() === 200 && reloadResp.headers()["etag"] === '"2"');
  item.original_ids.version = 2;

  const statusAfterResp = await statusAfterPromise;
  const statusAfterJson = await statusAfterResp.json().catch(() => null);
  recordHttp(item, {
    method: statusAfterResp.request().method(),
    path: new URL(statusAfterResp.url()).pathname,
    status: statusAfterResp.status(),
    if_match: statusAfterResp.request().headers()["if-match"] ?? null,
    etag: statusAfterResp.headers()["etag"] ?? null,
  });
  assertApi(item, "source-status after withdrawal reports withdrawn and DECISION_SOURCE_WITHDRAWN",
    "200/withdrawn/DECISION_SOURCE_WITHDRAWN",
    `${statusAfterResp.status()}/${statusAfterJson?.source?.state}/${statusAfterJson?.source?.reason_code}`,
    statusAfterResp.status() === 200
      && statusAfterJson?.source?.state === "withdrawn"
      && statusAfterJson?.source?.reason_code === "DECISION_SOURCE_WITHDRAWN");

  await listReloadPromise.catch(() => null);

  const topAlert = ctx.page.locator('section.decision-detail > p[role="alert"]').first();
  const terminalPanel = ctx.page.locator('section.decision-detail section[data-state="terminal"]');
  const blockDetails = ctx.page.locator("details").filter({ hasText: "來源阻擋紀錄" });
  const unavailableEl = ctx.page.locator("p.decision-unavailable");
  await topAlert.waitFor({ state: "visible" });
  await terminalPanel.waitFor({ state: "visible" });
  await terminalPanel.getByText("尚未對客").waitFor({ state: "visible" });
  await sourcePanel.getByText("來源已撤銷").waitFor({ state: "visible" });
  await blockDetails.waitFor({ state: "visible" });
  await unavailableEl.waitFor({ state: "visible" });

  const alertText = normalizeText(await topAlert.innerText());
  const briefMap = await readBriefMap(ctx.page);
  const terminalHeading = normalizeText(await terminalPanel.locator("h3").innerText());
  const terminalText = normalizeText(await terminalPanel.innerText());
  const blockText = normalizeText(await blockDetails.innerText());
  const sourceAfterText = normalizeText(await sourcePanel.innerText());
  const unavailableText = normalizeText(await unavailableEl.innerText());
  const commandFormCount = await ctx.page.locator("fieldset.decision-command").count();
  const row = ctx.page.locator("tbody tr").filter({ hasText: event.event_id });
  const rowText = normalizeText(await row.innerText());

  assertDom(item, "top alert reports 決策來源已撤銷。", "決策來源已撤銷。", alertText,
    alertText.includes("決策來源已撤銷。"));
  assertDom(item, "brief shows 來源已撤銷 and 已結案，不再派工", "來源已撤銷 / 已結案，不再派工",
    JSON.stringify(briefMap),
    briefMap["狀態"] === "來源已撤銷" && briefMap["下一步"] === "已結案，不再派工");
  assertDom(item, "terminal panel shows 已撤回 (not 不採用) and impact",
    "已撤回 / 來源已撤銷 / 已簽研究 0 件、未簽研究 0 件；尚未對客 / 新事實請建立有引用的新案。",
    `${terminalHeading} | ${terminalText}`,
    terminalHeading === "已撤回"
      && terminalText.includes("來源已撤銷")
      && terminalText.includes("已簽研究 0 件、未簽研究 0 件；尚未對客")
      && terminalText.includes("新事實請建立有引用的新案。"));
  assertDom(item, "source block record shows DECISION_SOURCE_WITHDRAWN v2 and stop dispatch",
    "決策來源已撤銷 / DECISION_SOURCE_WITHDRAWN / v2 / 來源已撤銷，此事件停止派工",
    blockText,
    blockText.includes("決策來源已撤銷")
      && blockText.includes("DECISION_SOURCE_WITHDRAWN")
      && blockText.includes("v2")
      && blockText.includes("來源已撤銷，此事件停止派工"));
  assertDom(item, "source status panel shows 來源已撤銷 and reason", "來源已撤銷 / 決策來源已撤銷",
    sourceAfterText,
    sourceAfterText.includes("來源已撤銷") && sourceAfterText.includes("決策來源已撤銷"));
  assertDom(item, "closed case shows unavailable notice and hides action form",
    "本案已結案。新事實請由來源建立新事件，不可在此重開。 / commandFormCount=0",
    `${unavailableText} | commandFormCount=${commandFormCount}`,
    unavailableText.includes("本案已結案。新事實請由來源建立新事件，不可在此重開。") && commandFormCount === 0);
  assertDom(item, "queue row shows 來源已撤銷 and 已結案，不再派工", "來源已撤銷 / 已結案，不再派工",
    rowText, rowText.includes("來源已撤銷") && rowText.includes("已結案，不再派工"));

  item.screenshots.after = await captureFramed(ctx, item, "S05.2.source_withdrawn-after.png", [
    { locator: topAlert, label: "C6 409 withdrawal alert" },
    { locator: ctx.page.locator("dl.decision-brief"), label: "C6 brief showing 來源已撤銷" },
    { locator: terminalPanel, label: "C6 terminal StatePanel showing 已撤回" },
  ], { scrollTarget: ctx.page.locator("#decision-detail-title"), block: "start" });
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.2.source_withdrawn-block.png", [
    { locator: blockDetails, label: "C6 open 來源阻擋紀錄" },
  ]));
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.2.source_withdrawn-status.png", [
    { locator: sourcePanel, label: "C6 source status panel showing 來源已撤銷" },
    { locator: unavailableEl, label: "C6 closed unavailable message" },
  ], { scrollTarget: sourcePanel, block: "start" }));
  item.screenshots.extra.push(await captureFramed(ctx, item, "S05.2.source_withdrawn-queue.png", [
    { locator: row, label: "C6 queue row showing 來源已撤銷" },
  ]));
  item.status = "passed";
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
      sourceNoticeTriggerFile: config.sourceNoticeTriggerFile || null,
      sourceNoticeAckFile: config.sourceNoticeAckFile || null,
      page,
      images,
      items,
      shared: {},
    };

    const handlers = {
      "S05.1.reviewable": [["analyst"], s05_1_reviewable],
      "S05.1.no_todo": [["analyst"], s05_1_no_todo],
      "S05.1.load_failed": [["analyst"], s05_1_load_failed],
      "S05.1.event_updated": [["analyst", "research-supervisor"], s05_1_event_updated],
      "S05.intake_quarantine_recovery": [["research-supervisor"], s05_intake_quarantine_recovery],
      "S05.quarantine_rbac": [["analyst", "research-supervisor"], s05_quarantine_rbac],
      "S05.1.source_conflict": [["analyst"], s05_1_source_conflict],
      "S05.2.source_not_found": [["research-supervisor"], s05_2_source_not_found],
      "S05.2.conflict_resolved": [["research-supervisor"], s05_2_conflict_resolved],
      "S05.2.awaiting_source": [["analyst"], s05_2_awaiting_source],
      "S05.2.source_withdrawn": [["research-supervisor"], s05_2_source_withdrawn],
    };

    for (const id of SCOPES[config.scope]) {
      const spec = handlers[id];
      assert.ok(spec, `handler not implemented for scope item: ${id}`);
      const [roles, fn] = spec;
      await runItem(ctx, id, roles, item => fn(ctx, item));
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
