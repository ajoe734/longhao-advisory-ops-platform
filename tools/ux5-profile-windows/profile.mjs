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

async function createLinkedCustomer(ctx, { proofRef, displayName }) {
  const operatorAuth = ctx.identities.byKey["cms-operator"].authorization;
  const res = await fetchJson(ctx.origin, "/api/v1/customers", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: operatorAuth,
      "Idempotency-Key": `ux5-profile-cust:${randomUUID()}`,
    },
    body: JSON.stringify({
      external_system: "legendflow",
      verified_identity_proof_ref: proofRef,
      display_name: displayName,
    }),
  });
  assert.equal(res.status, 201, `createLinkedCustomer failed: ${res.status} ${JSON.stringify(res.body)}`);
  assert.ok(nonEmptyString(res.body?.id), "createLinkedCustomer returned missing id");
  return res.body.id;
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
  const target = `${origin}/admin/?as=${encodeURIComponent(actorKey)}${cleanHash}`;
  if (page.url() === target) {
    await page.reload();
  } else {
    await page.goto(target);
  }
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
  assert.ok(inViewport, `element outside 1440x900 viewport (${label}): ${JSON.stringify(box)}`);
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

async function fillInput(locator, item, target, value) {
  await locator.waitFor({ state: "visible", timeout: 15000 });
  await locator.fill(value);
  item.ui_interactions.push({ type: "fill", target });
}

async function selectOption(locator, item, target, value) {
  await locator.waitFor({ state: "visible", timeout: 15000 });
  await locator.selectOption(value);
  item.ui_interactions.push({ type: "select", target });
}

async function checkBox(locator, item, target) {
  await locator.waitFor({ state: "visible", timeout: 15000 });
  await locator.check();
  item.ui_interactions.push({ type: "click", target });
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
    console.error(`[${id}] FAILED: ${item.first_failure_assertion}`);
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

// ------------------------------------------------------- S00.2.multi_contract
async function s00_2_multi_contract(ctx, item) {
  const mc = ctx.manifest.multi_contract;
  assert.ok(mc && nonEmptyString(mc.customer_id) && Array.isArray(mc.contract_ids) && mc.contract_ids.length >= 2, "missing multi_contract manifest");
  const [c1, c2] = mc.contract_ids;

  const get360Promise = ctx.page.waitForResponse(
    r => new URL(r.url()).pathname === `/api/v1/customers/${mc.customer_id}/360` && r.request().method() === "GET",
    { timeout: 15000 },
  );
  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${mc.customer_id}`);
  const get360Resp = await get360Promise;
  const body360 = await get360Resp.json();
  const customerVersion = body360?.customer?.version ?? 1;
  item.original_ids = { customer_id: mc.customer_id, contract_id: c1, second_contract_id: c2, version: customerVersion };

  recordApi(item, "GET /customers/{id}/360 returns 200", "200", String(get360Resp.status()), get360Resp.status() === 200);
  const statusBanner = ctx.page.locator("header.m01-panel p[role='status']").filter({ hasText: "多契約並行" });
  await statusBanner.waitFor({ state: "visible", timeout: 15000 });
  const bannerText = await statusBanner.innerText();
  const expectedBanner = "多契約並行・有效契約 2 份，請分別核對期間及權益。";
  recordDom(item, "顯示多契約並行與有效契約 2 份", expectedBanner, bannerText, bannerText.includes(expectedBanner));

  const beforeFile = "S00.2.multi_contract-before.png";
  await scrollAndCheck(ctx.page, statusBanner, "multi-contract-banner", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  const sourceTable = ctx.page.locator("section.m01-source-detail table");
  await sourceTable.waitFor({ state: "visible", timeout: 15000 });
  const tableText = await sourceTable.innerText();
  recordDom(item, "契約分區顯示第一份契約 ID", c1, tableText.includes(c1) ? c1 : "missing", tableText.includes(c1));
  recordDom(item, "契約分區顯示第二份契約 ID", c2, tableText.includes(c2) ? c2 : "missing", tableText.includes(c2));
  recordDom(item, "cms-operator 顯示須由有權角色開啟", "須由有權角色開啟", tableText.includes("須由有權角色開啟") ? "須由有權角色開啟" : "missing", tableText.includes("須由有權角色開啟"));

  const extraFile = "S00.2.multi_contract-extra-contracts.png";
  await scrollAndCheck(ctx.page, sourceTable, "contracts-summary-table", extraFile, item.viewport_checks);
  item.screenshots.extra.push(await takeShot(ctx.page, ctx.output, extraFile, ctx.images));

  await switchIdentity(ctx.page, ctx.origin, "contract-operator", `/customers/${mc.customer_id}`);
  const openContractBtn = ctx.page.getByRole("button", { name: "查看契約與權益" }).first();
  await openContractBtn.waitFor({ state: "visible", timeout: 15000 });
  const contractRespPromise = ctx.page.waitForResponse(
    r => new URL(r.url()).pathname === `/api/v1/contracts/${c1}` && r.request().method() === "GET",
    { timeout: 15000 },
  );
  await openContractBtn.click();
  item.ui_interactions.push({ type: "click", target: "button:查看契約與權益" });
  const contractResp = await contractRespPromise;
  recordApi(item, "GET /contracts/{id} returns 200", "200", String(contractResp.status()), contractResp.status() === 200);
  await ctx.page.waitForFunction(cid => window.location.hash === `#/contracts/${cid}`, c1, { timeout: 15000 });

  const contractMain = ctx.page.locator("main");
  await contractMain.getByText(c1, { exact: false }).first().waitFor({ state: "visible", timeout: 15000 });
  const contractText = await contractMain.innerText();
  recordDom(item, "契約頁顯示第一份契約 ID 與 effective 狀態", `${c1} / effective`, contractText.includes(c1) && contractText.includes("effective") ? `${c1} / effective` : contractText.slice(0, 160), contractText.includes(c1) && contractText.includes("effective"));
  recordApi(item, "多契約檢視無任何寫入請求", "0", String(item.http_responses.filter(r => WRITE_METHODS.has(r.method)).length), item.http_responses.every(r => !WRITE_METHODS.has(r.method)));

  const contractPanel = ctx.page.locator("section.m02-panel dl").first();
  const afterFile = "S00.2.multi_contract-after.png";
  await scrollAndCheck(ctx.page, contractPanel, "contract-detail-summary", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// ------------------------------------------------ S00.2.restricted_processing
async function s00_2_restricted_processing(ctx, item) {
  const probe = ctx.manifest.restricted_probe;
  assert.ok(probe && nonEmptyString(probe.customer_id), "missing restricted_probe manifest");
  const cid = probe.customer_id;

  const get360Promise = ctx.page.waitForResponse(
    r => new URL(r.url()).pathname === `/api/v1/customers/${cid}/360` && r.request().method() === "GET",
    { timeout: 15000 },
  );
  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${cid}`);
  const get360Resp = await get360Promise;
  const body360 = await get360Resp.json();
  const customerVersion = body360?.customer?.version ?? 1;
  item.original_ids = { customer_id: cid, version: customerVersion };

  const header = ctx.page.locator("header.m01-panel");
  await header.waitFor({ state: "visible", timeout: 15000 });
  const headerText = await header.innerText();
  recordDom(item, "未受限客戶實際顯示客戶狀態 prospect 且非限制處理中", "客戶狀態 prospect (無限制處理中)", headerText.includes("客戶狀態 prospect") && !headerText.includes("限制處理中") ? "客戶狀態 prospect" : headerText.slice(0, 160), headerText.includes("客戶狀態 prospect") && !headerText.includes("限制處理中"));

  const beforeFile = "S00.2.restricted_processing-before.png";
  await scrollAndCheck(ctx.page, header, "restricted-probe-header", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  item.status = "not_run";
  item.not_run_reason = "畫面實際顯示「客戶狀態 prospect」而非「限制處理中」，受測版本 8bc15462 無正式 HTTP API 或事件入口可將客戶狀態設為 restricted/blocked，工具依規範不直接改寫 StoreState";
  item.missing_prerequisites = [
    "將客戶狀態設為 restricted/blocked 的正式 HTTP 命令或事件消費入口（目前 8bc15462 僅有 Customer.to_api 映射與 Customer360 顯示分支）",
  ];
}

// ------------------------------------------------------------ S00.2.stale_data
async function s00_2_stale_data(ctx, item) {
  const stale = ctx.manifest.stale_data;
  assert.ok(stale && nonEmptyString(stale.customer_id) && nonEmptyString(stale.proof_ref), "missing stale_data manifest");
  const cid = stale.customer_id;
  const rid = randomUUID();

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${cid}`);
  const header = ctx.page.locator("header.m01-panel");
  await header.waitFor({ state: "visible", timeout: 15000 });
  const preText = await header.innerText();
  recordDom(item, "新收件送入前畫面不含資料過期提示", "absent:資料過期", preText.includes("資料過期") ? "present" : "absent", !preText.includes("資料過期"));

  const beforeFile = "S00.2.stale_data-before.png";
  await scrollAndCheck(ctx.page, header, "stale-header-before", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  await submitQuestionnaire(ctx, {
    proofRef: stale.proof_ref,
    registrationId: rid,
    customerId: cid,
    version: 1,
    answers: { horizon: "三年" },
    includeConsent: true,
  });
  item.original_ids = { customer_id: cid, registration_id: rid, version: 1 };

  await ctx.page.reload();
  await ctx.page.waitForFunction(key => document.querySelector(".identity select")?.value === key, "cms-operator", { timeout: 15000 });
  const staleBanner = ctx.page.locator("header.m01-panel p[role='status']").filter({ hasText: "資料過期" });
  await staleBanner.waitFor({ state: "visible", timeout: 15000 });
  const afterHeaderText = await header.innerText();
  const expectedStale = "2 項投資資料結論已逾覆核日，或網站最新資料尚未核對。完成前不可用於新承接，請由原流程更新，勿手填。";
  recordDom(item, "顯示網站資料第 1 版・待人工核對", "網站資料第 1 版・待人工核對", afterHeaderText.includes("網站資料第 1 版・待人工核對") ? "matched" : "missing", afterHeaderText.includes("網站資料第 1 版・待人工核對"));
  recordDom(item, "顯示資料過期橫幅與不可用於新承接說明", expectedStale, afterHeaderText.includes(expectedStale) ? expectedStale : afterHeaderText.slice(0, 200), afterHeaderText.includes("資料過期") && afterHeaderText.includes(expectedStale));

  const afterFile = "S00.2.stale_data-after.png";
  await scrollAndCheck(ctx.page, header, "stale-header-after", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);

  const profileBtn = ctx.page.locator('article[aria-label="投資 Profile"] button');
  await profileBtn.waitFor({ state: "visible", timeout: 15000 });
  await profileBtn.click();
  item.ui_interactions.push({ type: "click", target: "article:投資 Profile button" });
  const profileTable = ctx.page.locator("section.m01-source-detail table");
  await profileTable.getByText("網站最新資料尚未核對，不可用於新承接", { exact: false }).first().waitFor({ state: "visible", timeout: 15000 });
  const tableText = await profileTable.innerText();
  recordDom(item, "投資 Profile 摘要標示網站最新資料尚未核對", "・網站最新資料尚未核對，不可用於新承接", tableText.includes("・網站最新資料尚未核對，不可用於新承接") ? "matched" : "missing", tableText.includes("・網站最新資料尚未核對，不可用於新承接"));

  const extraFile = "S00.2.stale_data-extra-profile.png";
  await scrollAndCheck(ctx.page, profileTable, "stale-profile-table", extraFile, item.viewport_checks);
  item.screenshots.extra.push(await takeShot(ctx.page, ctx.output, extraFile, ctx.images));
}

// -------------------------------------------------- S00.2.suspected_duplicate
async function s00_2_suspected_duplicate(ctx, item) {
  const dupACustomerId = await createLinkedCustomer(ctx, {
    proofRef: ctx.manifest.proofs.dup_a,
    displayName: "合成疑似重複甲",
  });
  const dupARid = randomUUID();
  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.dup_a,
    registrationId: dupARid,
    customerId: dupACustomerId,
    version: 1,
    answers: { horizon: "三年" },
    includeConsent: true,
  });

  await switchIdentity(ctx.page, ctx.origin, "cms-supervisor", `/customers/${dupACustomerId}`);
  const header = ctx.page.locator("header.m01-panel");
  await header.waitFor({ state: "visible", timeout: 15000 });
  const preDupCount = await ctx.page.locator('section[aria-label="身分疑似重複"]').count();
  recordDom(item, "第二筆同電話註冊送入前無疑似重複提示", "0", String(preDupCount), preDupCount === 0);

  const beforeFile = "S00.2.suspected_duplicate-before.png";
  await scrollAndCheck(ctx.page, header, "dup-a-header-before", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  // Intentionally omit customerId and consent so webhook triggers new customer + duplicate-phone MergeCase.
  const dupBRid = randomUUID();
  const createdB = await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.dup_b,
    registrationId: dupBRid,
    customerId: null,
    version: 1,
    answers: { horizon: "三年" },
    includeConsent: false,
  });
  const dupBCustomerId = createdB.customer_id;
  recordApi(item, "共用電話產生兩個獨立客戶主檔且不自動合併", "distinct customer IDs", dupACustomerId !== dupBCustomerId ? "distinct" : "merged", dupACustomerId !== dupBCustomerId);

  await switchIdentity(ctx.page, ctx.origin, "cms-supervisor", `/customers/${dupBCustomerId}`);
  const dupBanner = ctx.page.locator('section[aria-label="身分疑似重複"]');
  await dupBanner.waitFor({ state: "visible", timeout: 15000 });
  const dupText = await dupBanner.innerText();
  recordDom(item, "顯示身分疑似重複與身分待釐清停止新承接", "身分疑似重複・身分待釐清，已停止本次新承接", dupText.includes("身分疑似重複・身分待釐清，已停止本次新承接") ? "matched" : dupText.slice(0, 160), dupText.includes("身分疑似重複・身分待釐清，已停止本次新承接"));
  recordDom(item, "顯示核定關聯前各自保留不會自動合併", "核定關聯前兩筆資料各自保留，不會自動合併。", dupText.includes("核定關聯前兩筆資料各自保留，不會自動合併。") ? "matched" : dupText.slice(0, 160), dupText.includes("核定關聯前兩筆資料各自保留，不會自動合併。"));

  const caseBtn = ctx.page.locator("button").filter({ hasText: /^核對身分案 / }).first();
  await caseBtn.waitFor({ state: "visible", timeout: 15000 });
  const caseBtnLabel = (await caseBtn.innerText()).trim();
  const caseId = caseBtnLabel.replace("核對身分案 ", "").trim();
  assert.ok(nonEmptyString(caseId), `failed to parse merge case id from button: ${caseBtnLabel}`);

  item.original_ids = { customer_id: dupBCustomerId, registration_id: dupBRid, merge_case_id: caseId, version: 1 };
  ctx.shared.dupACustomerId = dupACustomerId;
  ctx.shared.dupBCustomerId = dupBCustomerId;
  ctx.shared.dupBRid = dupBRid;
  ctx.shared.dupMergeCaseId = caseId;

  const afterFile = "S00.2.suspected_duplicate-after.png";
  await scrollAndCheck(ctx.page, dupBanner, "suspected-duplicate-banner", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// ------------------------------------------------------------ S01.1.reviewable
async function s01_1_reviewable(ctx, item, confirmDialogs) {
  const expectedAnswers = { horizon: "三年", occupation: "教師" };
  const customerId = await createLinkedCustomer(ctx, {
    proofRef: ctx.manifest.proofs.reviewable,
    displayName: "合成核對可核客戶",
  });
  const rid = randomUUID();
  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.reviewable,
    registrationId: rid,
    customerId,
    version: 1,
    answers: expectedAnswers,
    includeConsent: true,
  });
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

  const extraFile = "S01.1.reviewable-extra-checklist.png";
  await scrollAndCheck(ctx.page, reviewSection.locator("table").first(), "checklist-table-before", extraFile, item.viewport_checks);
  item.screenshots.extra.push(await takeShot(ctx.page, ctx.output, extraFile, ctx.images));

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

  await reviewSection.getByText("已完成核對・固定核對第 1 版", { exact: false }).first().waitFor({ state: "visible", timeout: 15000 });
  await ctx.page.getByText("網站資料第 1 版・已完成核對", { exact: false }).first().waitFor({ state: "visible", timeout: 15000 });
  const afterMain = await ctx.page.locator("main").innerText();
  recordDom(item, "核對後顯示已完成核對・固定核對第 1 版", "已完成核對・固定核對第 1 版", afterMain.includes("已完成核對・固定核對第 1 版") ? "matched" : "missing", afterMain.includes("已完成核對・固定核對第 1 版"));
  recordDom(item, "客戶 360 標頭更新為網站資料第 1 版・已完成核對", "網站資料第 1 版・已完成核對", afterMain.includes("網站資料第 1 版・已完成核對") ? "matched" : "missing", afterMain.includes("網站資料第 1 版・已完成核對"));
  recordDom(item, "已完成核對後完成與不接受按鈕皆停用", "both disabled", (await completeBtn.isDisabled()) && (await ctx.page.getByRole("button", { name: "記錄本版不接受", exact: true }).isDisabled()) ? "both disabled" : "still enabled", (await completeBtn.isDisabled()) && (await ctx.page.getByRole("button", { name: "記錄本版不接受", exact: true }).isDisabled()));

  const afterFile = "S01.1.reviewable-after.png";
  await scrollAndCheck(ctx.page, reviewSection.locator("table.m01-actions"), "actions-table-after", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// ------------------------------------------------------------ S01.1.no_pending
async function s01_1_no_pending(ctx, item) {
  const customerId = ctx.shared.reviewedCustomerId;
  const rid = ctx.shared.reviewedRid;
  assert.ok(nonEmptyString(customerId) && nonEmptyString(rid), "S01.1.no_pending requires reviewedCustomerId and reviewedRid from S01.1.reviewable");
  item.original_ids = { customer_id: customerId, registration_id: rid, version: 1 };

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registrations`);
  const reviewSelect = ctx.page.locator('select[name="review_state"]');
  await selectOption(reviewSelect, item, "select:review_state=checked", "checked");

  const queueTable = ctx.page.locator('section[aria-label="網站註冊收件"] table');
  await queueTable.waitFor({ state: "visible", timeout: 15000 });
  const checkedText = await queueTable.innerText();
  recordDom(item, "篩選已完成核對顯示已結案收件", `${rid} / 已完成核對`, checkedText.includes(rid) && checkedText.includes("已完成核對") ? "matched" : checkedText.slice(0, 160), checkedText.includes(rid) && checkedText.includes("已完成核對"));

  const beforeFile = "S01.1.no_pending-before.png";
  await scrollAndCheck(ctx.page, queueTable, "queue-checked-table", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  await selectOption(reviewSelect, item, "select:review_state=awaiting_review", "awaiting_review");
  const emptyPanel = ctx.page.locator('section[data-state="empty"]');
  await emptyPanel.waitFor({ state: "visible", timeout: 15000 });
  const emptyText = await emptyPanel.innerText();
  const failedCount = await ctx.page.locator('[data-state="failed"]').count();
  recordDom(item, "篩選待人工核對顯示目前沒有待核對資料", "目前沒有符合條件的工作 / 目前沒有待核對資料", emptyText.slice(0, 160), emptyText.includes("目前沒有符合條件的工作") && emptyText.includes("目前沒有待核對資料"));
  recordDom(item, "空狀態非載入失敗面板", "failed=0", `failed=${failedCount}`, failedCount === 0);

  const afterFile = "S01.1.no_pending-after.png";
  await scrollAndCheck(ctx.page, emptyPanel, "queue-empty-panel", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// ------------------------------------------------- S01.1.unreadable_document
async function s01_1_unreadable_document(ctx, item) {
  const customerId = await createLinkedCustomer(ctx, {
    proofRef: ctx.manifest.proofs.unreadable,
    displayName: "合成文件不可讀客戶",
  });
  const rid = randomUUID();
  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.unreadable,
    registrationId: rid,
    customerId,
    version: 1,
    answers: { horizon: "三年" },
    includeConsent: true,
    missingAttachment: true,
  });
  item.original_ids = { customer_id: customerId, registration_id: rid, version: 1 };

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registration=${rid}&version=1`);
  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.waitFor({ state: "visible", timeout: 15000 });

  const returnedPanel = ctx.page.locator('[data-state="returned"]');
  await returnedPanel.waitFor({ state: "visible", timeout: 15000 });
  const returnedText = await returnedPanel.innerText();
  recordDom(item, "顯示文件不可讀・來源待查且提示勿要求客戶重送", "文件不可讀・來源待查 / 請勿要求客戶重送", returnedText.slice(0, 180), returnedText.includes("文件不可讀・來源待查") && returnedText.includes("請勿要求客戶重送"));

  const extraFile = "S01.1.unreadable_document-extra-returned.png";
  await scrollAndCheck(ctx.page, returnedPanel, "unreadable-returned-panel", extraFile, item.viewport_checks);
  item.screenshots.extra.push(await takeShot(ctx.page, ctx.output, extraFile, ctx.images));

  const reviewText = await reviewSection.innerText();
  recordDom(item, "工作區顯示來源原件尚未查明與不可讀", "來源原件尚未查明，請先轉同步調查 / 不可讀", reviewText.includes("來源原件尚未查明，請先轉同步調查") && reviewText.includes("不可讀") ? "matched" : "missing", reviewText.includes("來源原件尚未查明，請先轉同步調查") && reviewText.includes("不可讀"));
  const askCount = await ctx.page.getByRole("button", { name: "提出更正要求", exact: true }).count();
  const bringDisabled = await ctx.page.getByRole("button", { name: "帶入更正要求", exact: true }).isDisabled();
  const completeDisabled = await ctx.page.getByRole("button", { name: "完成本次核對", exact: true }).isDisabled();
  const investigateBtn = ctx.page.getByRole("button", { name: "轉同步調查", exact: true });
  const investigateEnabled = !(await investigateBtn.isDisabled());
  recordDom(item, "阻擋索件與完成核對並啟用轉同步調查", "ask=0, bring=disabled, complete=disabled, investigate=enabled", `ask=${askCount}, bring=${bringDisabled}, complete=${completeDisabled}, investigate=${investigateEnabled}`, askCount === 0 && bringDisabled && completeDisabled && investigateEnabled);

  const beforeFile = "S01.1.unreadable_document-before.png";
  await scrollAndCheck(ctx.page, reviewSection.locator("table.m01-actions"), "unreadable-actions-before", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  const invPostPromise = ctx.page.waitForResponse(
    r => r.url().endsWith(`/api/v1/legendflow/registrations/${rid}/sync-investigations`) && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "轉同步調查");
  const invResp = await invPostPromise;
  recordApi(item, "POST /sync-investigations returns 201", "201", String(invResp.status()), invResp.status() === 201);
  recordApi(item, "POST /sync-investigations sends strong If-Match", '"1"', invResp.request().headers()["if-match"] ?? "missing", invResp.request().headers()["if-match"] === '"1"');
  const invBody = JSON.parse(invResp.request().postData() || "{}");
  recordApi(item, "POST /sync-investigations reason_code=local_original_unverified", "local_original_unverified", String(invBody.reason_code), invBody.reason_code === "local_original_unverified");

  const invSection = ctx.page.locator('section[aria-label="同步調查"]');
  await invSection.getByText("等待技術修復", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  const invText = await invSection.innerText();
  recordDom(item, "同步調查區顯示等待技術修復", "等待技術修復", invText.slice(0, 140), invText.includes("等待技術修復"));
  recordDom(item, "轉同步調查後調查與帶入更正按鈕停用", "both disabled", (await investigateBtn.isDisabled()) && (await ctx.page.getByRole("button", { name: "帶入更正要求", exact: true }).isDisabled()) ? "both disabled" : "enabled", (await investigateBtn.isDisabled()) && (await ctx.page.getByRole("button", { name: "帶入更正要求", exact: true }).isDisabled()));

  const afterFile = "S01.1.unreadable_document-after.png";
  await scrollAndCheck(ctx.page, invSection, "sync-investigation-section", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// --------------------------------------------- S01.1.insufficient_permission
async function s01_1_insufficient_permission(ctx, item) {
  const secretHorizon = "祕密期限五年";
  const secretOccupation = "祕密醫師";
  const customerId = await createLinkedCustomer(ctx, {
    proofRef: ctx.manifest.proofs.perm,
    displayName: "合成權限核對客戶",
  });
  const rid = randomUUID();
  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.perm,
    registrationId: rid,
    customerId,
    version: 1,
    answers: { horizon: secretHorizon, occupation: secretOccupation },
    includeConsent: true,
  });
  item.original_ids = { customer_id: customerId, registration_id: rid, version: 1 };

  await switchIdentity(ctx.page, ctx.origin, "finance-operator", `/customers/${customerId}`);
  const lookupInput = ctx.page.getByLabel("LegendFlow 註冊收件 ID");
  await fillInput(lookupInput, item, "input:LegendFlow 註冊收件 ID", rid);
  const deniedRespPromise = ctx.page.waitForResponse(
    r => new URL(r.url()).pathname === `/api/v1/legendflow/registrations/${rid}` && r.request().method() === "GET",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "開啟收件");
  const deniedResp = await deniedRespPromise;
  recordApi(item, "finance-operator GET registration returns 403", "403", String(deniedResp.status()), deniedResp.status() === 403);

  const deniedPanel = ctx.page.locator('[data-state="denied"]');
  await deniedPanel.waitFor({ state: "visible", timeout: 15000 });
  const deniedText = await deniedPanel.innerText();
  const mainText = await ctx.page.locator("main").innerText();
  recordDom(item, "無權角色顯示拒讀面板與轉授權提示", "無權限查看此收件，請洽契約營運 / 請洽授權人員接手", deniedText.slice(0, 160), deniedText.includes("無權限查看此收件，請洽契約營運") && deniedText.includes("請洽授權人員接手"));
  recordDom(item, "無權角色畫面未洩漏原始答案或開始核對按鈕", "no secret answers or start btn", !mainText.includes(secretHorizon) && !mainText.includes(secretOccupation) && !mainText.includes("開始核對") ? "hidden" : "leaked", !mainText.includes(secretHorizon) && !mainText.includes(secretOccupation) && !mainText.includes("開始核對"));

  const beforeFile = "S01.1.insufficient_permission-before.png";
  await scrollAndCheck(ctx.page, deniedPanel, "permission-denied-panel", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  await switchIdentity(ctx.page, ctx.origin, "cms-supervisor", `/customers/${customerId}?registration=${rid}&version=1`);
  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.getByText("版本與核對紀錄", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  const supText = await reviewSection.innerText();
  const reasonInputCount = await ctx.page.locator('input[name="review_reason"]').count();
  const allDisabled = (
    (await ctx.page.getByRole("button", { name: "完成本次核對", exact: true }).isDisabled()) &&
    (await ctx.page.getByRole("button", { name: "記錄本版不接受", exact: true }).isDisabled()) &&
    (await ctx.page.getByRole("button", { name: "帶入更正要求", exact: true }).isDisabled()) &&
    (await ctx.page.getByRole("button", { name: "轉同步調查", exact: true }).isDisabled())
  );
  recordDom(item, "唯讀角色 cms-supervisor 四項操作按鈕全數停用", "all 4 disabled", allDisabled ? "all 4 disabled" : "some enabled", allDisabled);
  recordDom(item, "唯讀角色顯示目前角色不能作核對結論且無意見輸入欄", "目前角色不能作核對結論 / reason_input=0", `${supText.includes("目前角色不能作核對結論")} / ${reasonInputCount}`, supText.includes("目前角色不能作核對結論") && reasonInputCount === 0);
  recordApi(item, "權限驗證流程無任何寫入請求", "0", String(item.http_responses.filter(r => WRITE_METHODS.has(r.method)).length), item.http_responses.every(r => !WRITE_METHODS.has(r.method)));

  const afterFile = "S01.1.insufficient_permission-after.png";
  await scrollAndCheck(ctx.page, reviewSection.locator("table.m01-actions"), "supervisor-disabled-actions", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// ----------------------------------------------------- S01.1.version_updated
async function s01_1_version_updated(ctx, item) {
  const customerId = await createLinkedCustomer(ctx, {
    proofRef: ctx.manifest.proofs.ver_upd,
    displayName: "合成改版核對客戶",
  });
  const rid = randomUUID();
  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.ver_upd,
    registrationId: rid,
    customerId,
    version: 1,
    answers: { horizon: "三年", income: "穩定" },
    includeConsent: true,
  });

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registration=${rid}&version=1`);
  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.getByText("版本與核對紀錄", { exact: false }).waitFor({ state: "visible", timeout: 15000 });

  await checkBox(ctx.page.locator('input[aria-label="標記疑點 horizon"]'), item, "checkbox:標記疑點 horizon");
  await fillInput(ctx.page.locator('input[name="review_reason"]'), item, "input:review_reason", "期限與用途不一致");

  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.ver_upd,
    registrationId: rid,
    customerId,
    version: 2,
    answers: { horizon: "五年", income: "穩定" },
    includeConsent: true,
  });
  item.original_ids = { customer_id: customerId, registration_id: rid, version: 2, stale_version: 1 };

  const stalePostPromise = ctx.page.waitForResponse(
    r => r.url().endsWith(`/api/v1/legendflow/registrations/${rid}/reviews`) && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "記錄本版不接受");
  const staleResp = await stalePostPromise;
  recordApi(item, "舊版 POST /reviews 回傳預期 412", "412", String(staleResp.status()), staleResp.status() === 412);
  recordApi(item, "舊版 POST /reviews 帶入 If-Match \"1\"", '"1"', staleResp.request().headers()["if-match"] ?? "missing", staleResp.request().headers()["if-match"] === '"1"');
  const staleBody = JSON.parse(staleResp.request().postData() || "{}");
  recordApi(item, "舊版 POST /reviews body 正確", "not_accepted + horizon + 期限與用途不一致", JSON.stringify(staleBody), staleBody.conclusion === "not_accepted" && Array.isArray(staleBody.item_codes) && staleBody.item_codes[0] === "horizon" && staleBody.reason_code === "期限與用途不一致");

  const stalePanel = reviewSection.locator('[data-state="failed"]');
  await stalePanel.waitFor({ state: "visible", timeout: 15000 });
  const staleText = await stalePanel.innerText();
  recordDom(item, "顯示網站已有新版且意見已保留為草稿", "網站已有新版，本次結果尚未送出。意見已保留為草稿", staleText.slice(0, 160), staleText.includes("網站已有新版，本次結果尚未送出。意見已保留為草稿"));

  const beforeFile = "S01.1.version_updated-before.png";
  await scrollAndCheck(ctx.page, stalePanel, "version-updated-stale-panel", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  await clickButton(ctx.page, item, "重新載入");
  const changedPanel = ctx.page.locator('[data-state="changed"]');
  await changedPanel.waitFor({ state: "visible", timeout: 15000 });
  await clickButton(ctx.page, item, "比較差異");
  await clickButton(ctx.page, item, "核對新版");

  await reviewSection.getByText("固定核對第 2 版", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  const opinionBox = reviewSection.locator("fieldset.m01-opinion");
  await opinionBox.waitFor({ state: "visible", timeout: 15000 });
  const opinionText = await opinionBox.innerText();
  recordDom(item, "新版工作區保留第 1 版未送出意見作為參考草稿", "第 1 版未送出的意見（僅供參考） / horizon / 期限與用途不一致", opinionText.slice(0, 180), opinionText.includes("第 1 版未送出的意見（僅供參考）") && opinionText.includes("horizon") && opinionText.includes("期限與用途不一致"));
  const currentReasonVal = await ctx.page.locator('input[name="review_reason"]').inputValue();
  const currentChecked = await ctx.page.locator('input[aria-label="標記疑點 horizon"]').isChecked();
  recordDom(item, "新版表單未自動帶入舊版理由或勾選", 'reason="" checked=false', `reason="${currentReasonVal}" checked=${currentChecked}`, currentReasonVal === "" && currentChecked === false);

  const afterFile = "S01.1.version_updated-after.png";
  await scrollAndCheck(ctx.page, opinionBox, "version-updated-draft-box", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);

  const diffTable = reviewSection.locator("table").filter({ hasText: "已變更" }).first();
  await diffTable.waitFor({ state: "visible", timeout: 15000 });
  const diffText = await diffTable.innerText();
  recordDom(item, "差異表顯示 horizon 由三年改為五年且 income 維持穩定相同", "horizon 三年->五年 已變更 / income 穩定 相同", diffText.slice(0, 200), diffText.includes("horizon") && diffText.includes("三年") && diffText.includes("五年") && diffText.includes("已變更") && diffText.includes("income") && diffText.includes("穩定") && diffText.includes("相同"));

  const extraFile = "S01.1.version_updated-extra-diff.png";
  await scrollAndCheck(ctx.page, diffTable, "version-updated-diff-table", extraFile, item.viewport_checks);
  item.screenshots.extra.push(await takeShot(ctx.page, ctx.output, extraFile, ctx.images));
}

// ------------------------------------------------------ S01.2.pending_submit
async function s01_2_pending_submit(ctx, item, confirmDialogs) {
  const customerId = await createLinkedCustomer(ctx, {
    proofRef: ctx.manifest.proofs.corr,
    displayName: "合成更正要求客戶",
  });
  const rid = randomUUID();
  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.corr,
    registrationId: rid,
    customerId,
    version: 1,
    answers: { horizon: "三年", purpose: "退休" },
    includeConsent: true,
  });
  ctx.shared.corrCustomerId = customerId;
  ctx.shared.corrRid = rid;

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registration=${rid}&version=1`);
  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.getByText("版本與核對紀錄", { exact: false }).waitFor({ state: "visible", timeout: 15000 });

  await checkBox(ctx.page.locator('input[aria-label="標記疑點 horizon"]'), item, "checkbox:標記疑點 horizon");
  await clickButton(ctx.page, item, "帶入更正要求");

  const dialog = ctx.page.locator("dialog[open]");
  await dialog.waitFor({ state: "visible", timeout: 15000 });
  const horizonCb = dialog.locator('input[value="horizon"]');
  recordDom(item, "更正抽屜自動勾選已標記題目 horizon", "checked", (await horizonCb.isChecked()) ? "checked" : "unchecked", await horizonCb.isChecked());

  const publicReason = "請確認預計使用資金的時間，回網站修改原答案";
  const internalNote = "內部：與申辦說明矛盾";
  await fillInput(dialog.locator('input[name="reason_code"]'), item, "input:reason_code", publicReason);
  await fillInput(dialog.locator('input[name="internal_note"]'), item, "input:internal_note", internalNote);

  const dialogText = await dialog.innerText();
  const previewParagraph = dialog.locator('h4:has-text("送往網站的要求預覽") + p');
  const previewText = await previewParagraph.innerText();
  recordDom(item, "抽屜標題為資料更正要求・待送出", "資料更正要求・待送出", dialogText.includes("資料更正要求・待送出") ? "matched" : "missing", dialogText.includes("資料更正要求・待送出"));
  recordDom(item, "對客預覽含更正項目與對客理由且不含內部註記", `題目 horizon + ${publicReason} (無內部註記)`, previewText, previewText.includes("題目 horizon") && previewText.includes(publicReason) && !previewText.includes(internalNote));
  recordDom(item, "抽屜顯示提出要求不代表已聯絡", "網站通知文案與連結尚無回傳，提出要求不代表已聯絡。", dialogText.includes("網站通知文案與連結尚無回傳，提出要求不代表已聯絡。") ? "matched" : "missing", dialogText.includes("網站通知文案與連結尚無回傳，提出要求不代表已聯絡。"));

  const beforeFile = "S01.2.pending_submit-before.png";
  await scrollAndCheck(ctx.page, dialog.locator("h3#correction-title"), "correction-drawer-title", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  const corrPostPromise = ctx.page.waitForResponse(
    r => r.url().endsWith(`/api/v1/legendflow/registrations/${rid}/correction-requests`) && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "送出更正要求");
  const corrResp = await corrPostPromise;
  const corrJson = await corrResp.json();
  const reqId = corrJson?.id;
  assert.ok(nonEmptyString(reqId), "correction-requests response missing id");
  item.original_ids = { customer_id: customerId, registration_id: rid, correction_request_id: reqId, version: 1 };
  ctx.shared.corrRequestId = reqId;

  recordApi(item, "POST /correction-requests returns 202", "202", String(corrResp.status()), corrResp.status() === 202);
  recordApi(item, "POST /correction-requests sends strong If-Match", '"1"', corrResp.request().headers()["if-match"] ?? "missing", corrResp.request().headers()["if-match"] === '"1"');
  const sentBody = JSON.parse(corrResp.request().postData() || "{}");
  recordApi(item, "POST /correction-requests body 分離對客理由與內部註記", "requested_fields=[horizon], reason_code, note", JSON.stringify(sentBody), Array.isArray(sentBody.requested_fields) && sentBody.requested_fields[0] === "horizon" && sentBody.reason_code === publicReason && sentBody.note === internalNote);
  recordDialog(item, "對客確認視窗不含內部註記", "absent:內部：", (confirmDialogs.at(-1) ?? "").includes("內部：") ? "leaked" : "absent", !(confirmDialogs.at(-1) ?? "").includes("內部："));

  const openSection = ctx.page.locator('section[aria-labelledby="legendflow-receipt-title"] > section').filter({ hasText: `已有未結要求・${reqId}` }).first();
  await openSection.getByText("網站通知已送出", { exact: false }).first().waitFor({ state: "visible", timeout: 15000 });
  const openText = await openSection.innerText();
  recordDom(item, "送出後顯示已有未結要求與網站通知已送出", `已有未結要求・${reqId} / 網站通知已送出`, openText.slice(0, 180), openText.includes(`已有未結要求・${reqId}`) && openText.includes("網站通知已送出"));

  const afterFile = "S01.2.pending_submit-after.png";
  await scrollAndCheck(ctx.page, openSection, "open-correction-section", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// ------------------------------------------------- S01.2.open_request_exists
async function s01_2_open_request_exists(ctx, item) {
  const customerId = ctx.shared.corrCustomerId;
  const rid = ctx.shared.corrRid;
  const reqId = ctx.shared.corrRequestId;
  assert.ok(nonEmptyString(customerId) && nonEmptyString(rid) && nonEmptyString(reqId), "S01.2.open_request_exists requires state from S01.2.pending_submit");
  item.original_ids = { customer_id: customerId, registration_id: rid, correction_request_id: reqId, version: 1 };

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registration=${rid}&version=1`);
  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.getByText("版本與核對紀錄", { exact: false }).waitFor({ state: "visible", timeout: 15000 });

  const mainText = await ctx.page.locator("main").innerText();
  recordDom(item, "顯示既有未結要求與等待新版阻擋文字", `已有未結要求・${reqId} / 本版疑點未釐清，須等客戶在網站提交新版`, mainText.includes(`已有未結要求・${reqId}`) && mainText.includes("本版疑點未釐清，須等客戶在網站提交新版") ? "matched" : "missing", mainText.includes(`已有未結要求・${reqId}`) && mainText.includes("本版疑點未釐清，須等客戶在網站提交新版"));
  const askCount = await ctx.page.getByRole("button", { name: "提出更正要求", exact: true }).count();
  const completeDisabled = await ctx.page.getByRole("button", { name: "完成本次核對", exact: true }).isDisabled();
  const bringDisabled = await ctx.page.getByRole("button", { name: "帶入更正要求", exact: true }).isDisabled();
  const suppBtn = ctx.page.getByRole("button", { name: "補充原更正要求", exact: true });
  const suppEnabled = !(await suppBtn.isDisabled());
  recordDom(item, "停用帶入與完成核對並開放補充原更正要求", "ask=0, complete=disabled, bring=disabled, supp=enabled", `ask=${askCount}, complete=${completeDisabled}, bring=${bringDisabled}, supp=${suppEnabled}`, askCount === 0 && completeDisabled && bringDisabled && suppEnabled);
  recordDom(item, "停用原因提示已有未結要求請在下方補充原要求", "已有未結要求，請在下方補充原要求", mainText.includes("已有未結要求，請在下方補充原要求") ? "matched" : "missing", mainText.includes("已有未結要求，請在下方補充原要求"));

  const beforeFile = "S01.2.open_request_exists-before.png";
  await scrollAndCheck(ctx.page, reviewSection.locator("table.m01-actions"), "open-request-actions-before", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  await clickButton(ctx.page, item, "補充原更正要求");
  const dialog = ctx.page.locator("dialog[open]");
  await dialog.waitFor({ state: "visible", timeout: 15000 });
  const suppReason = "請改第三題，不是文件日期";
  await fillInput(dialog.locator('input[name="supplement_reason"]'), item, "input:supplement_reason", suppReason);

  const suppPostPromise = ctx.page.waitForResponse(
    r => r.url().endsWith(`/api/v1/legendflow/registrations/${rid}/correction-requests`) && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "送出補充");
  const suppResp = await suppPostPromise;
  recordApi(item, "補充 POST /correction-requests returns 202", "202", String(suppResp.status()), suppResp.status() === 202);
  recordApi(item, "補充 POST /correction-requests sends strong If-Match", '"1"', suppResp.request().headers()["if-match"] ?? "missing", suppResp.request().headers()["if-match"] === '"1"');
  const sentBody = JSON.parse(suppResp.request().postData() || "{}");
  recordApi(item, "補充 payload 含 supplements_request_id", reqId, String(sentBody.supplements_request_id), sentBody.supplements_request_id === reqId && sentBody.reason_code === suppReason && Array.isArray(sentBody.requested_fields) && sentBody.requested_fields[0] === "horizon");

  const corrTable = ctx.page.locator('section[aria-label="更正要求"] table');
  await corrTable.getByText("補充原要求", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  const corrTableText = await corrTable.innerText();
  recordDom(item, "更正要求表顯示補充原要求與補充說明", `補充原要求 / ${suppReason}`, corrTableText.slice(0, 220), corrTableText.includes("補充原要求") && corrTableText.includes(suppReason));

  const afterFile = "S01.2.open_request_exists-after.png";
  await scrollAndCheck(ctx.page, corrTable, "open-request-corr-table", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// --------------------------------------- S01.2.customer_returned_new_version
async function s01_2_customer_returned_new_version(ctx, item, confirmDialogs) {
  const customerId = ctx.shared.corrCustomerId;
  const rid = ctx.shared.corrRid;
  assert.ok(nonEmptyString(customerId) && nonEmptyString(rid), "S01.2.customer_returned_new_version requires corrCustomerId and corrRid");

  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.corr,
    registrationId: rid,
    customerId,
    version: 2,
    answers: { horizon: "五年", purpose: "退休" },
    includeConsent: true,
  });
  item.original_ids = { customer_id: customerId, registration_id: rid, version: 2 };

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registration=${rid}&version=2`);
  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.getByText("版本與核對紀錄", { exact: false }).waitFor({ state: "visible", timeout: 15000 });

  const diffTable = reviewSection.locator("table").filter({ hasText: "已變更" }).first();
  await diffTable.waitFor({ state: "visible", timeout: 15000 });
  const diffText = await diffTable.innerText();
  recordDom(item, "新版差異表顯示 horizon 三年改五年已變更且 purpose 相同", "horizon 三年 五年 已變更 / purpose 退休 相同", diffText.slice(0, 220), diffText.includes("horizon") && diffText.includes("三年") && diffText.includes("五年") && diffText.includes("已變更") && diffText.includes("purpose") && diffText.includes("退休") && diffText.includes("相同"));
  const completeBtn = ctx.page.getByRole("button", { name: "完成本次核對", exact: true });
  recordDom(item, "新版完成本次核對按鈕啟用", "enabled", (await completeBtn.isDisabled()) ? "disabled" : "enabled", !(await completeBtn.isDisabled()));

  const beforeFile = "S01.2.customer_returned_new_version-before.png";
  await scrollAndCheck(ctx.page, diffTable, "returned-v2-diff-table", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  const reviewPostPromise = ctx.page.waitForResponse(
    r => r.url().endsWith(`/api/v1/legendflow/registrations/${rid}/reviews`) && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "完成本次核對");
  const reviewResp = await reviewPostPromise;
  recordApi(item, "v2 POST /reviews returns 201", "201", String(reviewResp.status()), reviewResp.status() === 201);
  recordApi(item, "v2 POST /reviews sends strong If-Match \"2\"", '"2"', reviewResp.request().headers()["if-match"] ?? "missing", reviewResp.request().headers()["if-match"] === '"2"');
  recordDialog(item, "確認視窗說明結束 2 筆更正要求", "結束 2 筆更正要求", confirmDialogs.at(-1) ?? "", (confirmDialogs.at(-1) ?? "").includes("結束 2 筆更正要求"));

  const corrTable = ctx.page.locator('section[aria-label="更正要求"] table');
  await reviewSection.getByText("已完成核對・固定核對第 2 版", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  await corrTable.getByText("已由核對結論結案", { exact: false }).first().waitFor({ state: "visible", timeout: 15000 });
  const afterMain = await ctx.page.locator("main").innerText();
  const corrRowsCount = await corrTable.locator("tbody tr").count();
  const closedText = await corrTable.innerText();
  recordDom(item, "結案後顯示已完成核對第 2 版且無未結要求標題", "已完成核對・固定核對第 2 版 & absent:已有未結要求", afterMain.includes("已完成核對・固定核對第 2 版") && !afterMain.includes("已有未結要求") ? "matched" : "mismatch", afterMain.includes("已完成核對・固定核對第 2 版") && !afterMain.includes("已有未結要求"));
  recordDom(item, "兩筆更正紀錄留存並標示已由核對結論結案", "2 rows closed", `rows=${corrRowsCount}, matches=${(closedText.match(/已由核對結論結案/g) || []).length}`, corrRowsCount === 2 && (closedText.match(/已由核對結論結案/g) || []).length === 2);

  const afterFile = "S01.2.customer_returned_new_version-after.png";
  await scrollAndCheck(ctx.page, corrTable, "returned-v2-corr-closed-table", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
}

// ------------------------------------------------- S01.2.identity_unresolved
async function s01_2_identity_unresolved(ctx, item, confirmDialogs) {
  const dupA = ctx.shared.dupACustomerId;
  const dupB = ctx.shared.dupBCustomerId;
  const dupBRid = ctx.shared.dupBRid;
  const caseId = ctx.shared.dupMergeCaseId;
  assert.ok(nonEmptyString(dupA) && nonEmptyString(dupB) && nonEmptyString(dupBRid) && nonEmptyString(caseId), "S01.2.identity_unresolved requires duplicate case from S00.2.suspected_duplicate");

  await switchIdentity(ctx.page, ctx.origin, "cms-supervisor", `/customers/${dupB}`);
  await clickButton(ctx.page, item, `核對身分案 ${caseId}`);
  const dialog = ctx.page.locator("dialog[open]");
  await dialog.waitFor({ state: "visible", timeout: 15000 });
  await dialog.getByText("影響清單", { exact: false }).waitFor({ state: "visible", timeout: 15000 });

  const approveRadio = dialog.locator('input[value="approve"]');
  const dialogText = await dialog.innerText();
  recordDom(item, "缺少異人本人驗證依據時停用核准合併", "approve disabled + 聯絡資料相同不足以認定本人", `${await approveRadio.isDisabled()}`, (await approveRadio.isDisabled()) && dialogText.includes("聯絡資料相同不足以認定本人，須先由另一位人員補入本人驗證依據") && dialogText.includes("相同電話或信箱僅是線索"));

  const beforeFile = "S01.2.identity_unresolved-before.png";
  await scrollAndCheck(ctx.page, dialog.locator("fieldset"), "merge-decision-fieldset", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  await checkBox(dialog.locator('input[value="request_changes"]'), item, "radio:request_changes");
  await fillInput(dialog.locator('input[name="merge_reason"]'), item, "input:merge_reason", "仍無法確認本人");

  const decidePostPromise = ctx.page.waitForResponse(
    r => r.url().endsWith(`/api/v1/customer-merges/${caseId}/decision`) && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await clickButton(ctx.page, item, "送出身分判定");
  const decideResp = await decidePostPromise;
  const decideJson = await decideResp.json();
  const nextVersion = decideJson?.version ?? 2;
  item.original_ids = { customer_id: dupB, registration_id: dupBRid, merge_case_id: caseId, version: nextVersion };

  recordApi(item, "POST /customer-merges/{id}/decision returns 200", "200", String(decideResp.status()), decideResp.status() === 200);
  recordApi(item, "POST /customer-merges/{id}/decision sends strong If-Match \"1\"", '"1"', decideResp.request().headers()["if-match"] ?? "missing", decideResp.request().headers()["if-match"] === '"1"');
  const sentBody = JSON.parse(decideResp.request().postData() || "{}");
  recordApi(item, "decision=request_changes 未自動合併", "request_changes", String(sentBody.decision), sentBody.decision === "request_changes" && sentBody.reason_code === "仍無法確認本人");
  recordDialog(item, "確認視窗說明身分待釐清停止本次新承接", "身分待釐清，停止本次新承接", confirmDialogs.at(-1) ?? "", (confirmDialogs.at(-1) ?? "").includes("身分待釐清，停止本次新承接"));

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${dupB}`);
  const dupBanner = ctx.page.locator('section[aria-label="身分疑似重複"]');
  await dupBanner.waitFor({ state: "visible", timeout: 15000 });
  const bannerText = await dupBanner.innerText();
  recordDom(item, "判定後客戶 360 顯示身分待釐清，已停止本次新承接", "身分待釐清，已停止本次新承接", bannerText.slice(0, 140), bannerText.includes("身分待釐清，已停止本次新承接"));

  await clickButton(ctx.page, item, `核對身分案 ${caseId}`);
  const opDialog = ctx.page.locator("dialog[open]");
  await opDialog.waitFor({ state: "visible", timeout: 15000 });
  await opDialog.getByText("身分待釐清，等待本人驗證依據", { exact: false }).waitFor({ state: "visible", timeout: 15000 });
  const opDialogText = await opDialog.innerText();
  const submitCount = await opDialog.getByRole("button", { name: "送出身分判定", exact: true }).count();
  recordDom(item, "合併抽屜顯示身分待釐清與判定理由紀錄", "身分待釐清，等待本人驗證依據 / 仍無法確認本人", opDialogText.slice(0, 220), opDialogText.includes("身分待釐清，等待本人驗證依據") && opDialogText.includes("仍無法確認本人") && submitCount === 0);

  const afterFile = "S01.2.identity_unresolved-after.png";
  await scrollAndCheck(ctx.page, opDialog.locator("dl.m01-detail-list"), "merge-unresolved-details", afterFile, item.viewport_checks);
  item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);

  const authSup = ctx.identities.byKey["cms-supervisor"].authorization;
  const checkA = await fetchJson(ctx.origin, `/api/v1/customers/${dupA}/360`, { headers: { Authorization: authSup } });
  const checkB = await fetchJson(ctx.origin, `/api/v1/customers/${dupB}/360`, { headers: { Authorization: authSup } });
  recordApi(item, "兩筆客戶主檔皆未合併", "status != merged", `A=${checkA.body?.customer?.status}, B=${checkB.body?.customer?.status}`, checkA.status === 200 && checkB.status === 200 && checkA.body?.customer?.status !== "merged" && checkB.body?.customer?.status !== "merged");
}

// ------------------------------------------------ S01.2.notification_pending
async function s01_2_notification_pending(ctx, item) {
  const customerId = await createLinkedCustomer(ctx, {
    proofRef: ctx.manifest.proofs.notif,
    displayName: "合成通知待查客戶",
  });
  const rid = randomUUID();
  await submitQuestionnaire(ctx, {
    proofRef: ctx.manifest.proofs.notif,
    registrationId: rid,
    customerId,
    version: 1,
    answers: { horizon: "三年" },
    includeConsent: true,
  });

  await switchIdentity(ctx.page, ctx.origin, "cms-operator", `/customers/${customerId}?registration=${rid}&version=1`);
  await clickButton(ctx.page, item, "開始核對");
  const reviewSection = ctx.page.locator("section.m01-review");
  await reviewSection.getByText("版本與核對紀錄", { exact: false }).waitFor({ state: "visible", timeout: 15000 });

  await checkBox(ctx.page.locator('input[aria-label="標記疑點 horizon"]'), item, "checkbox:標記疑點 horizon");
  await clickButton(ctx.page, item, "帶入更正要求");
  const dialog = ctx.page.locator("dialog[open]");
  await dialog.waitFor({ state: "visible", timeout: 15000 });
  const reasonText = "請確認通知待查期限";
  await fillInput(dialog.locator('input[name="reason_code"]'), item, "input:reason_code", reasonText);

  const beforeFile = "S01.2.notification_pending-before.png";
  await scrollAndCheck(ctx.page, dialog.locator("h3#correction-title"), "notif-drawer-title", beforeFile, item.viewport_checks);
  item.screenshots.before = await takeShot(ctx.page, ctx.output, beforeFile, ctx.images);

  let notifReqId = null;
  await setCorrectionAdapterMode(ctx.providerControlDir, "timeout");
  try {
    item.synthetic_provider_trigger = {
      mechanism: CORRECTION_PROVIDER_MECHANISM,
      adapter: CORRECTION_ADAPTER_NAME,
      failure_mode: "timeout",
      note: "透過工具控制檔切換外部合成 provider LocalLegendFlowCorrectionAdapter.failure_mode=timeout，不寄出任何通知，不改寫 M01 StoreState",
    };
    const corrPostPromise = ctx.page.waitForResponse(
      r => r.url().endsWith(`/api/v1/legendflow/registrations/${rid}/correction-requests`) && r.request().method() === "POST",
      { timeout: 15000 },
    );
    await clickButton(ctx.page, item, "送出更正要求");
    const corrResp = await corrPostPromise;
    const corrJson = await corrResp.json();
    notifReqId = corrJson?.id;
    assert.ok(nonEmptyString(notifReqId), "notification_pending response missing id");
    item.original_ids = { customer_id: customerId, registration_id: rid, correction_request_id: notifReqId, version: 1 };

    recordApi(item, "POST /correction-requests returns 202 (timeout mode)", "202", String(corrResp.status()), corrResp.status() === 202);
    recordApi(item, "POST /correction-requests sends strong If-Match", '"1"', corrResp.request().headers()["if-match"] ?? "missing", corrResp.request().headers()["if-match"] === '"1"');
    const sentBody = JSON.parse(corrResp.request().postData() || "{}");
    recordApi(item, "POST /correction-requests payload valid", "horizon + 請確認通知待查期限", JSON.stringify(sentBody), Array.isArray(sentBody.requested_fields) && sentBody.requested_fields[0] === "horizon" && sentBody.reason_code === reasonText);

    const unknownPanel = ctx.page.locator('[data-state="unknown"]');
    await unknownPanel.waitFor({ state: "visible", timeout: 15000 });
    const unknownText = await unknownPanel.innerText();
    recordDom(item, "顯示通知結果待查面板與原請求 ID", `通知結果待查。請查詢原筆，核對網站回執。 / ${notifReqId}`, unknownText.slice(0, 220), unknownText.includes("通知結果待查。請查詢原筆，核對網站回執。") && unknownText.includes(notifReqId));

    const corrSection = ctx.page.locator('section[aria-label="更正要求"]');
    await corrSection.waitFor({ state: "visible", timeout: 15000 });
    const corrSectionText = await corrSection.innerText();
    const suppCount = await corrSection.getByRole("button", { name: "補充原更正要求", exact: true }).count();
    recordDom(item, "通知待查期間禁止送出補充並顯示狀態", "通知結果待查 / 前一則通知確認送達前不能再送出補充。 / supp=0", `${corrSectionText.includes("通知結果待查")} / ${corrSectionText.includes("前一則通知確認送達前不能再送出補充。")} / supp=${suppCount}`, corrSectionText.includes("通知結果待查") && corrSectionText.includes("前一則通知確認送達前不能再送出補充。") && suppCount === 0);

    const afterFile = "S01.2.notification_pending-after.png";
    await scrollAndCheck(ctx.page, unknownPanel, "notification-pending-unknown-panel", afterFile, item.viewport_checks);
    item.screenshots.after = await takeShot(ctx.page, ctx.output, afterFile, ctx.images);
  } finally {
    await setCorrectionAdapterMode(ctx.providerControlDir, null);
  }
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
      "S00.2.multi_contract": [["cms-operator", "contract-operator"], s00_2_multi_contract],
      "S00.2.restricted_processing": [["cms-operator"], s00_2_restricted_processing],
      "S00.2.stale_data": [["cms-operator"], s00_2_stale_data],
      "S00.2.suspected_duplicate": [["cms-supervisor"], s00_2_suspected_duplicate],
      "S01.1.reviewable": [["cms-operator"], s01_1_reviewable],
      "S01.1.no_pending": [["cms-operator"], s01_1_no_pending],
      "S01.1.unreadable_document": [["cms-operator"], s01_1_unreadable_document],
      "S01.1.insufficient_permission": [["finance-operator", "cms-supervisor"], s01_1_insufficient_permission],
      "S01.1.version_updated": [["cms-operator"], s01_1_version_updated],
      "S01.2.pending_submit": [["cms-operator"], s01_2_pending_submit],
      "S01.2.open_request_exists": [["cms-operator"], s01_2_open_request_exists],
      "S01.2.customer_returned_new_version": [["cms-operator"], s01_2_customer_returned_new_version],
      "S01.2.identity_unresolved": [["cms-supervisor", "cms-operator"], s01_2_identity_unresolved],
      "S01.2.notification_pending": [["cms-operator"], s01_2_notification_pending],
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
