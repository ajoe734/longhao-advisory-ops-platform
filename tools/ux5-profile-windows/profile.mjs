// Hosted Windows Edge collector for UX5-PROFILE-DEV-14 (S00.2, S01.1, S01.2).
// Pure helpers are exported for offline node:test on Linux without Playwright.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

export const SCHEMA = "UX5-Profile-Windows/1";
export const EXPECTED_PRODUCT_SHA = "8bc154624188388ec47adf48dc0da7a42c115e99";
export const EXPECTED_TENANT_ID = "3e624789-e990-5c6b-bf39-82de2afce2c8";
export const VIEWPORT = { width: 1440, height: 900 };
export const CORRECTION_PROVIDER_MECHANISM = "tool_serve_correction_adapter_mode";
export const CORRECTION_ADAPTER_NAME = "LocalLegendFlowCorrectionAdapter";

export const SCOPES = {
  "s01-1-reviewable": ["S01.1.reviewable"],
  full: [
    "S00.2.multi_contract",
    "S00.2.restricted_processing",
    "S00.2.stale_data",
    "S00.2.suspected_duplicate",
    "S01.1.reviewable",
    "S01.1.no_pending",
    "S01.1.unreadable_document",
    "S01.1.insufficient_permission",
    "S01.1.version_updated",
    "S01.2.pending_submit",
    "S01.2.open_request_exists",
    "S01.2.customer_returned_new_version",
    "S01.2.identity_unresolved",
    "S01.2.notification_pending", // MUST remain last
  ],
};

export const VALID_STATUSES = new Set(["passed", "failed", "not_run"]);
export const VALID_INTERACTION_TYPES = new Set(["click", "fill", "select", "keyboard", "dialog_accept"]);
export const VALID_DEFECT_CLASSES = new Set(["product", "operation", "environment"]);
export const WRITE_METHODS = new Set(["POST", "PATCH", "PUT", "DELETE"]);

const VERSIONED_WRITE_SUFFIXES = [
  "/reviews",
  "/correction-requests",
  "/sync-investigations",
  "/resolution",
  "/decision",
  "/withdrawal",
];

const CORRECTION_REQUEST_ITEMS = new Set([
  "S01.2.pending_submit",
  "S01.2.open_request_exists",
  "S01.2.notification_pending",
]);

const HEX40 = /^[0-9a-f]{40}$/;
const HEX64 = /^[0-9a-f]{64}$/;
const SAFE_IMAGE_NAME = /^[A-Za-z0-9._-]+\.png$/;
const IF_MATCH_RE = /^"[1-9][0-9]*"$/;

function nonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

export function hasOriginalId(originalIds) {
  if (!originalIds || typeof originalIds !== "object" || Array.isArray(originalIds)) return false;
  return nonEmptyString(originalIds.customer_id) || nonEmptyString(originalIds.registration_id);
}

export function hasOriginalVersion(originalIds) {
  if (!originalIds || typeof originalIds !== "object" || Array.isArray(originalIds)) return false;
  return Object.entries(originalIds).some(([key, value]) => {
    if (key.endsWith("_version_id")) return false;
    if (key !== "version" && !key.endsWith("_version")) return false;
    return typeof value === "number" && Number.isInteger(value) && value >= 1;
  });
}

export function isVersionedWritePath(path) {
  const clean = String(path).split("?", 1)[0];
  return VERSIONED_WRITE_SUFFIXES.some(suffix => clean.endsWith(suffix));
}

function validateScreenshotRef(ref, label, images, referenced, errors) {
  if (!ref || typeof ref !== "object" || Array.isArray(ref)) {
    errors.push(`${label}: invalid screenshot ref`);
    return;
  }
  const keys = Object.keys(ref).sort();
  if (keys.length !== 2 || keys[0] !== "file" || keys[1] !== "sha256") {
    errors.push(`${label}: screenshot ref must contain only file and sha256`);
    return;
  }
  if (typeof ref.file !== "string" || !SAFE_IMAGE_NAME.test(ref.file)) {
    errors.push(`${label}: unsafe screenshot file name`);
    return;
  }
  if (typeof ref.sha256 !== "string" || !HEX64.test(ref.sha256)) {
    errors.push(`${label}: invalid screenshot sha256`);
    return;
  }
  if (!Object.hasOwn(images, ref.file)) {
    errors.push(`${label}: screenshot missing from images map (${ref.file})`);
    return;
  }
  if (images[ref.file] !== ref.sha256) {
    errors.push(`${label}: screenshot digest mismatch in images map (${ref.file})`);
    return;
  }
  referenced.add(ref.file);
}

function validateViewportCheck(check, itemId, images, errors) {
  if (!check || typeof check !== "object" || Array.isArray(check)) {
    errors.push(`${itemId}: viewport check must be object`);
    return;
  }
  if (!nonEmptyString(check.label)) errors.push(`${itemId}: viewport check missing label`);
  if (check.in_viewport !== true) errors.push(`${itemId}: element not in viewport (${check.label})`);
  if (typeof check.screenshot !== "string" || !SAFE_IMAGE_NAME.test(check.screenshot) || !Object.hasOwn(images, check.screenshot)) {
    errors.push(`${itemId}: viewport check screenshot invalid or missing (${check.screenshot})`);
  }
  if (!check.viewport || check.viewport.width !== VIEWPORT.width || check.viewport.height !== VIEWPORT.height) {
    errors.push(`${itemId}: viewport check must be 1440x900`);
  }
  const b = check.box;
  if (!b || typeof b !== "object") {
    errors.push(`${itemId}: viewport check missing box`);
    return;
  }
  for (const k of ["x", "y", "width", "height"]) {
    if (typeof b[k] !== "number" || !Number.isFinite(b[k])) {
      errors.push(`${itemId}: invalid box.${k}`);
      return;
    }
  }
  if (b.width <= 0 || b.height <= 0) errors.push(`${itemId}: zero-sized bounding box`);
  if (b.x < -1 || b.y < -1 || b.x + b.width > VIEWPORT.width + 1 || b.y + b.height > VIEWPORT.height + 1) {
    errors.push(`${itemId}: bounding box outside 1440x900 viewport`);
  }
}

function validateSyntheticProviderTrigger(trigger, itemId, errors) {
  if (trigger == null) return;
  if (typeof trigger !== "object" || Array.isArray(trigger)) {
    errors.push(`${itemId}: synthetic_provider_trigger must be object or null`);
    return;
  }
  if (trigger.mechanism !== CORRECTION_PROVIDER_MECHANISM) {
    errors.push(`${itemId}: synthetic_provider_trigger.mechanism must be ${CORRECTION_PROVIDER_MECHANISM}`);
  }
  if (trigger.adapter !== CORRECTION_ADAPTER_NAME) {
    errors.push(`${itemId}: synthetic_provider_trigger.adapter must be ${CORRECTION_ADAPTER_NAME}`);
  }
  if (trigger.failure_mode !== "timeout") {
    errors.push(`${itemId}: synthetic_provider_trigger.failure_mode must be timeout`);
  }
  if (!nonEmptyString(trigger.note)) {
    errors.push(`${itemId}: synthetic_provider_trigger.note missing`);
  }
}

export function validateEvidenceBundle(bundle, expectedScope) {
  const errors = [];
  if (!bundle || typeof bundle !== "object" || Array.isArray(bundle)) {
    return ["bundle must be object"];
  }
  if (!Object.hasOwn(SCOPES, expectedScope)) {
    return [`unknown scope: ${expectedScope}`];
  }
  if (bundle.schema !== SCHEMA) errors.push(`unexpected schema: ${bundle.schema}`);
  if (bundle.product_sha !== EXPECTED_PRODUCT_SHA) {
    errors.push(`product_sha mismatch: expected ${EXPECTED_PRODUCT_SHA}, got ${bundle.product_sha}`);
  }
  if (typeof bundle.tool_sha !== "string" || !HEX40.test(bundle.tool_sha)) {
    errors.push(`invalid tool_sha: ${bundle.tool_sha}`);
  }
  if (bundle.scope !== expectedScope) errors.push(`scope mismatch: ${bundle.scope}`);
  if (!nonEmptyString(bundle.run_id)) errors.push("missing run_id");
  if (!nonEmptyString(bundle.attempt)) errors.push("missing attempt");
  if (!nonEmptyString(bundle.fixture_session_id)) errors.push("missing fixture_session_id");

  const images = bundle.images;
  if (!images || typeof images !== "object" || Array.isArray(images)) {
    errors.push("images must be object");
    return errors;
  }
  for (const [name, digest] of Object.entries(images)) {
    if (!SAFE_IMAGE_NAME.test(name)) errors.push(`unsafe image key: ${name}`);
    if (typeof digest !== "string" || !HEX64.test(digest)) errors.push(`invalid image digest: ${name}`);
  }

  const expectedList = SCOPES[expectedScope];
  const expectedSet = new Set(expectedList);
  if (!Array.isArray(bundle.items)) {
    errors.push("items must be array");
    return errors;
  }

  const seen = new Set();
  const referenced = new Set();
  for (const item of bundle.items) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      errors.push("item must be object");
      continue;
    }
    const id = item.id;
    if (!nonEmptyString(id) || !expectedSet.has(id)) {
      errors.push(`unexpected or missing item id: ${id}`);
      continue;
    }
    if (seen.has(id)) {
      errors.push(`duplicate item id: ${id}`);
      continue;
    }
    seen.add(id);

    if (!VALID_STATUSES.has(item.status)) {
      errors.push(`${id}: invalid status ${item.status}`);
    }
    const roles = item.roles_used;
    if (!Array.isArray(roles) || roles.some(r => !nonEmptyString(r))) {
      errors.push(`${id}: roles_used must be array of non-empty strings`);
    }
    if (!Array.isArray(item.ui_interactions)) {
      errors.push(`${id}: ui_interactions must be array`);
    } else {
      for (const step of item.ui_interactions) {
        if (!step || !VALID_INTERACTION_TYPES.has(step.type) || !nonEmptyString(step.target)) {
          errors.push(`${id}: invalid ui_interaction`);
        }
      }
    }
    if (!Array.isArray(item.assertions)) {
      errors.push(`${id}: assertions must be array`);
    } else {
      for (const a of item.assertions) {
        if (!a || !["dom", "api", "dialog"].includes(a.source) || !nonEmptyString(a.description) || typeof a.passed !== "boolean") {
          errors.push(`${id}: invalid assertion`);
        }
      }
    }
    if (!Array.isArray(item.viewport_checks)) {
      errors.push(`${id}: viewport_checks must be array`);
    } else {
      for (const vc of item.viewport_checks) {
        validateViewportCheck(vc, id, images, errors);
      }
    }
    if (!Array.isArray(item.http_responses)) {
      errors.push(`${id}: http_responses must be array`);
    } else {
      for (const r of item.http_responses) {
        if (!r || !nonEmptyString(r.method) || !nonEmptyString(r.path) || !Number.isInteger(r.status)) {
          errors.push(`${id}: invalid http_response`);
          continue;
        }
        const method = String(r.method).toUpperCase();
        if (WRITE_METHODS.has(method)) {
          if (!r.request_body || typeof r.request_body !== "object" || Array.isArray(r.request_body)) {
            errors.push(`${id}: UI write ${method} ${r.path} must record request_body object`);
          }
          if (isVersionedWritePath(r.path)) {
            if (typeof r.if_match !== "string" || !IF_MATCH_RE.test(r.if_match)) {
              errors.push(`${id}: versioned UI write ${method} ${r.path} must record strong If-Match ETag`);
            }
          }
        }
      }
    }
    if (!item.original_ids || typeof item.original_ids !== "object" || Array.isArray(item.original_ids)) {
      errors.push(`${id}: original_ids must be object`);
    }
    validateSyntheticProviderTrigger(item.synthetic_provider_trigger, id, errors);

    const shots = item.screenshots;
    if (!shots || typeof shots !== "object" || Array.isArray(shots)) {
      errors.push(`${id}: screenshots must be object`);
    } else {
      for (const slot of ["before", "after", "failure"]) {
        if (shots[slot] != null) validateScreenshotRef(shots[slot], `${id}.${slot}`, images, referenced, errors);
      }
      if (!Array.isArray(shots.extra)) {
        errors.push(`${id}: screenshots.extra must be array`);
      } else {
        shots.extra.forEach((ref, idx) => validateScreenshotRef(ref, `${id}.extra[${idx}]`, images, referenced, errors));
      }
    }

    if (item.status === "passed") {
      if (!Array.isArray(roles) || roles.length === 0) errors.push(`${id}: passed requires non-empty roles_used`);
      if (!Array.isArray(item.assertions) || !item.assertions.some(a => a?.source === "dom" && a?.passed === true)) {
        errors.push(`${id}: passed requires at least one passing DOM assertion (API-only passed forbidden)`);
      }
      if (Array.isArray(item.assertions) && item.assertions.some(a => a?.passed === false)) {
        errors.push(`${id}: passed cannot contain failed assertions`);
      }
      if (!Array.isArray(item.viewport_checks) || item.viewport_checks.length === 0) {
        errors.push(`${id}: passed requires viewport_checks`);
      }
      if (!Array.isArray(item.http_responses) || item.http_responses.length === 0) {
        errors.push(`${id}: passed requires http_responses`);
      }
      if (!hasOriginalId(item.original_ids)) {
        errors.push(`${id}: passed requires customer_id or registration_id in original_ids`);
      }
      if (!hasOriginalVersion(item.original_ids)) {
        errors.push(`${id}: passed requires positive integer version in original_ids`);
      }
      if (!shots?.before || !shots?.after) {
        errors.push(`${id}: passed requires before and after screenshots`);
      }
      if (Array.isArray(item.http_responses)) {
        for (const r of item.http_responses) {
          const method = String(r?.method || "").toUpperCase();
          const path = String(r?.path || "");
          if (WRITE_METHODS.has(method) && r?.status >= 400) {
            const isExpectedStale =
              id === "S01.1.version_updated" &&
              method === "POST" &&
              path.split("?", 1)[0].endsWith("/reviews") &&
              r.status === 412;
            if (!isExpectedStale) {
              errors.push(`${id}: passed cannot have unexpected write failure ${method} ${path} -> ${r.status}`);
            }
          }
        }
      }
      if (CORRECTION_REQUEST_ITEMS.has(id) && Array.isArray(item.http_responses)) {
        const hasCorr = item.http_responses.some(r =>
          String(r?.method || "").toUpperCase() === "POST" &&
          String(r?.path || "").split("?", 1)[0].endsWith("/correction-requests") &&
          r?.status === 202 &&
          r?.request_body && typeof r.request_body === "object" &&
          Array.isArray(r.request_body.requested_fields) && r.request_body.requested_fields.length > 0 &&
          nonEmptyString(r.request_body.reason_code)
        );
        if (!hasCorr) {
          errors.push(`${id}: passed requires UI POST /correction-requests -> 202 with requested_fields and reason_code`);
        }
      }
      if (id === "S01.2.identity_unresolved" && Array.isArray(item.http_responses)) {
        const mergeWrites = item.http_responses.filter(r =>
          String(r?.method || "").toUpperCase() === "POST" &&
          String(r?.path || "").includes("/customer-merges/") &&
          String(r?.path || "").split("?", 1)[0].endsWith("/decision")
        );
        if (mergeWrites.length === 0) {
          errors.push(`${id}: passed requires UI POST /customer-merges/.../decision`);
        }
        for (const mw of mergeWrites) {
          if (mw.request_body?.decision !== "request_changes") {
            errors.push(`${id}: auto-merge forbidden; decision must be request_changes, got ${mw.request_body?.decision}`);
          }
          if (mw.status !== 200) {
            errors.push(`${id}: expected 200 on request_changes decision, got ${mw.status}`);
          }
        }
      }
      if (id === "S01.2.notification_pending") {
        if (!item.synthetic_provider_trigger) {
          errors.push(`${id}: passed requires synthetic_provider_trigger`);
        }
        const hasPendingDom = Array.isArray(item.assertions) && item.assertions.some(a =>
          a?.source === "dom" && a?.passed === true && String(a?.actual ?? "").includes("通知結果待查")
        );
        if (!hasPendingDom) {
          errors.push(`${id}: passed requires DOM assertion showing 通知結果待查`);
        }
      }
    } else if (item.status === "failed") {
      if (!nonEmptyString(item.first_failure_assertion)) errors.push(`${id}: failed requires first_failure_assertion`);
      if (!VALID_DEFECT_CLASSES.has(item.defect_classification)) errors.push(`${id}: failed requires valid defect_classification`);
      if (!shots?.before && !shots?.after && !shots?.failure) errors.push(`${id}: failed requires at least one screenshot`);
    } else if (item.status === "not_run") {
      if (!nonEmptyString(item.not_run_reason)) errors.push(`${id}: not_run requires not_run_reason`);
      if (!Array.isArray(item.missing_prerequisites) || item.missing_prerequisites.length === 0 ||
          item.missing_prerequisites.some(p => !nonEmptyString(p))) {
        errors.push(`${id}: not_run requires non-empty missing_prerequisites`);
      }
    }
  }

  for (const id of expectedList) {
    if (!seen.has(id)) errors.push(`missing item id: ${id}`);
  }
  for (const name of Object.keys(images)) {
    if (!referenced.has(name)) errors.push(`unreferenced image in images map: ${name}`);
  }
  return errors;
}

function writeJsonAtomic(path, data) {
  const tmp = `${path}.tmp`;
  writeFileSync(tmp, JSON.stringify(data, null, 2), "utf8");
  renameSync(tmp, path);
}

function loadPlaywright(productDir) {
  const load = createRequire(resolve(productDir, "apps/admin/package.json"));
  const pkg = load("./package.json");
  assert.equal(load("playwright/package.json").version, pkg.devDependencies.playwright, "playwright version mismatch");
  return load("playwright").chromium;
}

async function fetchJson(origin, path, options = {}) {
  const response = await fetch(`${origin}${path}`, {
    redirect: "error",
    signal: AbortSignal.timeout(15000),
    ...options,
  });
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  return { status: response.status, body, etag: response.headers.get("etag") ?? null };
}

async function waitReady(origin) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  for (let i = 0; i < 60; i++) {
    const res = await fetchJson(origin, "/health/ready").catch(() => null);
    if (res?.status === 200) {
      assert.deepEqual(
        [res.body.status, res.body.environment, res.body.provider_mode, res.body.loaded_modules],
        ["ready", "test", "synthetic", 14],
      );
      const ids = await fetchJson(origin, "/internal/platform/dev-identities");
      assert.equal(ids.status, 200);
      assert.equal(ids.body.tenant_id, EXPECTED_TENANT_ID);
      const byKey = {};
      const byAuth = {};
      for (const row of ids.body.items) {
        byKey[row.key] = row;
        byAuth[row.authorization] = row.key;
      }
      return { byKey, byAuth };
    }
    await delay(250);
  }
  throw new Error("synthetic runtime did not become ready");
}

async function uploadAsset(origin, actorAuth, { label, customer_id = null, content, classification = "customer_confidential" }) {
  const res = await fetchJson(origin, "/internal/platform/world/assets", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: actorAuth },
    body: JSON.stringify({ label, customer_id, content, classification }),
  });
  assert.equal(res.status, 201, `uploadAsset failed: ${res.status} ${JSON.stringify(res.body)}`);
  return res.body;
}

async function submitRegistration(origin, adapterAuth, payload) {
  const res = await fetchJson(origin, "/api/v1/webhooks/legendflow/registrations", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: adapterAuth,
      "Idempotency-Key": `ux5-profile-reg:${randomUUID()}`,
    },
    body: JSON.stringify(payload),
  });
  assert.equal(res.status, 202, `submitRegistration failed: ${res.status} ${JSON.stringify(res.body)}`);
  return res.body;
}

async function submitQuestionnaire(ctx, { proofRef, registrationId, customerId = null, version = 1, answers, includeConsent = true, missingAttachment = false }) {
  const adapterAuth = ctx.identities.byKey["legendflow-adapter"].authorization;
  const operatorAuth = ctx.identities.byKey["cms-operator"].authorization;
  const answerContent = JSON.stringify({
    answers: Object.entries(answers).map(([question_id, text_value]) => ({
      question_id, answer_type: "text", text_value,
    })),
  });
  const answerAsset = await uploadAsset(ctx.origin, operatorAuth, {
    label: `ux5-profile-answers-${registrationId}-v${version}`,
    customer_id: customerId,
    content: answerContent,
  });
  const attachments = [];
  if (missingAttachment) {
    attachments.push({
      asset_id: randomUUID(),
      attachment_version: version,
      sha256: "b".repeat(64),
      media_type: "application/pdf",
      readable: true,
    });
  } else {
    const fileAsset = await uploadAsset(ctx.origin, operatorAuth, {
      label: `ux5-profile-file-${registrationId}-v${version}`,
      customer_id: customerId,
      content: `synthetic-pdf-${registrationId}-v${version}`,
    });
    attachments.push({
      asset_id: fileAsset.asset_id,
      attachment_version: version,
      sha256: fileAsset.sha256,
      media_type: "application/pdf",
      readable: true,
    });
  }
  const consents = [];
  if (includeConsent) {
    const consentAsset = await uploadAsset(ctx.origin, operatorAuth, {
      label: `ux5-profile-consent-${registrationId}-v${version}`,
      customer_id: customerId,
      content: `synthetic-consent-${registrationId}-v${version}`,
    });
    consents.push({
      purpose: "privacy",
      document_version: "privacy-v1",
      document_sha256: consentAsset.sha256,
      granted: true,
      evidence_asset_id: consentAsset.asset_id,
    });
  }
  const payload = {
    event_id: randomUUID(),
    registration_id: registrationId,
    ...(customerId ? { customer_id: customerId } : {}),
    verified_identity_proof_ref: proofRef,
    event_version: version,
    submission_state: "submitted",
    occurred_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
    answers_version: `Q-${version}`,
    answer_snapshot_asset_id: answerAsset.asset_id,
    answer_sha256: answerAsset.sha256,
    attachments,
    consents,
  };
  return submitRegistration(ctx.origin, adapterAuth, payload);
}

async function setCorrectionAdapterMode(controlDir, failureMode) {
  const reqPath = join(controlDir, "correction-mode-request.json");
  const ackPath = join(controlDir, "correction-mode-ack.json");
  writeJsonAtomic(reqPath, { tenant_id: EXPECTED_TENANT_ID, failure_mode: failureMode });
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    try {
      const ack = JSON.parse(readFileSync(ackPath, "utf8"));
      if (ack.ok === true && ack.failure_mode === failureMode) return ack;
      if (ack.ok === false) throw new Error(`correction mode rejected: ${ack.error}`);
    } catch (err) {
      if (err.code !== "ENOENT" && !(err instanceof SyntaxError)) throw err;
    }
    await delay(50);
  }
  throw new Error(`timed out waiting for correction mode ack (${failureMode})`);
}

async function switchIdentity(page, origin, actorKey, hashPath) {
  const cleanHash = hashPath.startsWith("#") ? hashPath : `#${hashPath}`;
  await page.goto(`${origin}/admin/?as=${encodeURIComponent(actorKey)}${cleanHash}`);
  await page.waitForFunction(
    key => document.querySelector(".identity select")?.value === key,
    actorKey,
    { timeout: 15000 },
  );
}

async function scrollAndCheck(page, locator, label, screenshotName, viewportChecks) {
  await locator.waitFor({ state: "visible", timeout: 15000 });
  await locator.evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
  await delay(100);
  const box = await locator.boundingBox();
  assert.ok(box && box.width > 0 && box.height > 0, `element not visible with box: ${label}`);
  const inViewport =
    box.x >= -1 &&
    box.y >= -1 &&
    box.x + box.width <= VIEWPORT.width + 1 &&
    box.y + box.height <= VIEWPORT.height + 1;
  viewportChecks.push({
    label,
    screenshot: screenshotName,
    in_viewport: inViewport,
    viewport: { ...VIEWPORT },
    box: {
      x: Math.round(box.x * 100) / 100,
      y: Math.round(box.y * 100) / 100,
      width: Math.round(box.width * 100) / 100,
      height: Math.round(box.height * 100) / 100,
    },
  });
  assert.ok(inViewport, `element outside 1440x900 viewport (${label}): ${JSON.stringify(box)}`);
}

async function takeShot(page, outputDir, filename, images) {
  const path = join(outputDir, filename);
  const buf = await page.screenshot({ path, fullPage: false });
  const digest = sha256Hex(buf);
  images[filename] = digest;
  return { file: filename, sha256: digest };
}

function recordDom(item, description, expected, actual, ok) {
  item.assertions.push({
    source: "dom",
    description,
    expected: String(expected),
    actual: String(actual),
    passed: Boolean(ok),
  });
  if (!ok) {
    throw new Error(`DOM assertion failed: ${description} (expected=${expected}, actual=${actual})`);
  }
}

function recordApi(item, description, expected, actual, ok) {
  item.assertions.push({
    source: "api",
    description,
    expected: String(expected),
    actual: String(actual),
    passed: Boolean(ok),
  });
  if (!ok) {
    throw new Error(`API assertion failed: ${description} (expected=${expected}, actual=${actual})`);
  }
}

function recordDialog(item, description, expected, actual, ok) {
  item.assertions.push({
    source: "dialog",
    description,
    expected: String(expected),
    actual: String(actual),
    passed: Boolean(ok),
  });
  if (!ok) {
    throw new Error(`Dialog assertion failed: ${description} (expected=${expected}, actual=${actual})`);
  }
}

async function clickButton(page, item, label, { exact = true } = {}) {
  const btn = page.getByRole("button", { name: label, exact });
  await btn.waitFor({ state: "visible", timeout: 15000 });
  await btn.click();
  item.ui_interactions.push({ type: "click", target: `button:${label}` });
}

async function runItem(ctx, id, roles, fn) {
  const item = {
    id,
    status: "failed",
    roles_used: [...roles],
    ui_interactions: [],
    assertions: [],
    viewport_checks: [],
    http_responses: [],
    original_ids: {},
    synthetic_provider_trigger: null,
    screenshots: { before: null, after: null, failure: null, extra: [] },
    first_failure_assertion: null,
    defect_classification: null,
    not_run_reason: null,
    missing_prerequisites: [],
  };
  const confirmDialogs = [];
  const onDialog = async dialog => {
    confirmDialogs.push(dialog.message());
    item.ui_interactions.push({ type: "dialog_accept", target: `confirm:${dialog.message().slice(0, 80)}` });
    await dialog.accept();
  };
  const onResponse = async response => {
    const url = new URL(response.url());
    if (!url.pathname.startsWith("/api/v1/")) return;
    const req = response.request();
    const headers = req.headers();
    const method = req.method().toUpperCase();
    let requestBody = null;
    if (WRITE_METHODS.has(method)) {
      const raw = req.postData();
      if (raw) {
        try { requestBody = JSON.parse(raw); } catch { requestBody = { _raw: raw }; }
      } else {
        requestBody = {};
      }
    }
    const actor = ctx.identities.byAuth[headers.authorization] ?? "unknown";
    const entry = {
      method,
      path: url.pathname + url.search,
      status: response.status(),
      actor,
      ...(headers["if-match"] ? { if_match: headers["if-match"] } : {}),
      ...(headers["idempotency-key"] ? { idempotency_key: headers["idempotency-key"] } : {}),
      ...(response.headers().etag ? { etag: response.headers().etag } : {}),
      ...(requestBody !== null ? { request_body: requestBody } : {}),
    };
    item.http_responses.push(entry);
  };
  ctx.page.on("dialog", onDialog);
  ctx.page.on("response", onResponse);
  try {
    await fn(item, confirmDialogs);
    if (item.status !== "not_run") {
      item.status = "passed";
    }
  } catch (error) {
    item.status = "failed";
    item.first_failure_assertion = String(error?.message || error).slice(0, 500);
    item.defect_classification = error?.defectClass ?? "product";
    const failFile = `${id}-failure.png`;
    try {
      item.screenshots.failure = await takeShot(ctx.page, ctx.output, failFile, ctx.images);
    } catch {
      // Keep original failure assertion even if screenshot fails.
    }
  } finally {
    ctx.page.off("dialog", onDialog);
    ctx.page.off("response", onResponse);
    ctx.items.push(item);
  }
}

// ------------------------------------------------------------ S01.1.reviewable
async function s01_1_reviewable(ctx, item, confirmDialogs) {
  const expectedAnswers = { horizon: "三年", occupation: "教師" };
  const rid = randomUUID();
  const created = await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.reviewable,
    registrationId: rid,
    version: 1,
    answers: expectedAnswers,
    includeConsent: true,
  });
  const customerId = created.customer_id;
  item.original_ids = { customer_id: customerId, registration_id: rid, version: 1 };
  ctx.shared.reviewedCustomerId = customerId;
  ctx.shared.reviewedRid = rid;

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registrations`);
  const openBtn = ctx.page.getByRole("button", { name: `開啟收件 ${rid}` });
  await openBtn.waitFor({ state: "visible", timeout: 15000 });
  await openBtn.click();
  item.ui_interactions.push({ type: "click", target: `button:開啟收件 ${rid}` });

  const receiptHeading = ctx.page.locator("#legendflow-receipt-title");
  await receiptHeading.waitFor({ state: "visible", timeout: 15000 });
  const preText = await ctx.page.locator("main").innerText();
  recordDom(item, "原始答案在按下開始核對前不得顯示", "absent:三年", preText.includes("三年") ? "present" : "absent", !preText.includes("三年"));

  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.getByText("待人工核對", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  const beforeText = await reviewSection.innerText();
  recordDom(item, "核對工作區狀態為待人工核對且固定第 1 版", "待人工核對・固定核對第 1 版", beforeText.slice(0, 120), beforeText.includes("待人工核對") && beforeText.includes("固定核對第 1 版"));
  recordDom(item, "顯示獨立送入的問卷答案 horizon=三年", expectedAnswers.horizon, beforeText.includes(expectedAnswers.horizon) ? expectedAnswers.horizon : "missing", beforeText.includes(expectedAnswers.horizon));
  recordDom(item, "顯示獨立送入的問卷答案 occupation=教師", expectedAnswers.occupation, beforeText.includes(expectedAnswers.occupation) ? expectedAnswers.occupation : "missing", beforeText.includes(expectedAnswers.occupation));
  recordDom(item, "附件顯示 1 份可讀且授權顯示 1 項有證據", "可讀/有證據", beforeText.includes("可讀") && beforeText.includes("1 項有證據") ? "matched" : "missing", beforeText.includes("可讀") && beforeText.includes("1 項有證據"));

  const completeBtn = ctx.page.getByRole("button", { name: "完成本次核對", exact: true });
  recordDom(item, "完成本次核對按鈕啟用", "enabled", (await completeBtn.isDisabled()) ? "disabled" : "enabled", !(await completeBtn.isDisabled()));

  const beforeFile = "S01.1.reviewable-before.png";
  await scrollAndCheck(ctx.page, reviewSection.locator("table.m01-actions"), "actions-table-before", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  const reviewPostPromise = ctx.page.waitForResponse(
    r => r.url().endsWith(`/api/v1/legendflow/registrations/${rid}/reviews`) && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "完成本次核對");
  const reviewResp = await reviewPostPromise;
  await delay(300);

  recordApi(item, "POST /reviews returns 201", "201", String(reviewResp.status()), reviewResp.status() === 201);
  const sentHeaders = reviewResp.request().headers();
  recordApi(item, "POST /reviews sends strong If-Match", '"1"', sentHeaders["if-match"] ?? "missing", sentHeaders["if-match"] === '"1"');
  const sentBody = JSON.parse(reviewResp.request().postData() || "{}");
  recordApi(item, "POST /reviews body conclusion=accepted", '{"conclusion":"accepted"}', JSON.stringify(sentBody), sentBody.conclusion === "accepted" && Object.keys(sentBody).length === 1);
  recordDialog(item, "confirmImpact 說明版本與不代表簽約付款開通", "版本：1 + 不代表已簽約、付款或開通", confirmDialogs.at(-1) ?? "", (confirmDialogs.at(-1) ?? "").includes("版本：1") && (confirmDialogs.at(-1) ?? "").includes("不代表已簽約、付款或開通"));

  await reviewSection.getByText("已完成核對", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  await ctx.page.getByText("網站資料第 1 版・已完成核對", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  const afterMain = await ctx.page.locator("main").innerText();
  recordDom(item, "核對後顯示已完成核對・固定核對第 1 版", "已完成核對・固定核對第 1 版", afterMain.includes("已完成核對・固定核對第 1 版") ? "matched" : "missing", afterMain.includes("已完成核對・固定核對第 1 版"));
  recordDom(item, "客戶 360 標頭更新為網站資料第 1 版・已完成核對", "網站資料第 1 版・已完成核對", afterMain.includes("網站資料第 1 版・已完成核對") ? "matched" : "missing", afterMain.includes("網站資料第 1 版・已完成核對"));
  recordDom(item, "已完成核對後完成與不接受按鈕皆停用", "both disabled", (await completeBtn.isDisabled()) && (await ctx.page.getByRole("button", { name: "記錄本版不接受", exact: true }).isDisabled()) ? "both disabled" : "still enabled", (await completeBtn.isDisabled()) && (await ctx.page.getByRole("button", { name: "記錄本版不接受", exact: true }).isDisabled()));

  const afterFile = "S01.1.reviewable-after.png";
  await scrollAndCheck(ctx.page, reviewSection.locator("table.m01-actions"), "actions-table-after", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

async function runBrowser(config) {
  assert.equal(process.platform, "win32", "visible Edge requires win32");
  assert.equal(config.productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.match(config.toolSha, HEX40, "invalid tool SHA");
  assert.ok(Object.hasOwn(SCOPES, config.scope), `unknown scope: ${config.scope}`);

  const chromium = loadPlaywright(config.productDir);
  const identities = await waitReady(config.origin);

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

    const ctx = {
      origin: config.origin,
      output: resolve(config.output),
      providerControlDir: config.providerControlDir,
      manifest: config.manifest,
      identities,
      page,
      images,
      items,
      shared: {},
    };

    const handlers = {
      "S01.1.reviewable": [["cms-operator"], s01_1_reviewable],
    };

    for (const id of SCOPES[config.scope]) {
      const spec = handlers[id];
      assert.ok(spec, `handler not implemented for scope item: ${id}`);
      const [roles, fn] = spec;
      await runItem(ctx, id, roles, (item, dialogs) => fn(ctx, item, dialogs));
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
    writeJsonAtomic(join(resolve(config.output), "profile.json"), bundle);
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
    console.error("UX5 profile collector error:", error?.stack || error?.message || String(error));
    process.exitCode = 2;
  });
}
